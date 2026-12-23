# LRed Browser

**A fast, low-memory browser built on your OS's always-fresh engine.**

[![CI](https://github.com/project1rebirth/LRed-browser/actions/workflows/ci.yml/badge.svg)](https://github.com/project1rebirth/LRed-browser/actions/workflows/ci.yml)
![License](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Version](https://img.shields.io/badge/version-1.2.0-blue)

![LRed Browser on Linux (WebKit2GTK, CI screenshot)](docs/screenshot.png)

[По-русски](README.ru.md)

## Why another browser?

Browsers that bundle their own engine (Electron shells, CEF apps) ship a
Chromium that **rots between releases** — sites break because the JS
engine inside the app is months old. LRed Browser does the opposite: it
uses the **system engine, updated by the OS itself**:

| Platform | Engine | Updated by |
|---|---|---|
| Windows | WebView2 (Chromium) | Windows Update |
| Linux | WebKit2GTK | your package manager |
| macOS | WKWebView *(roadmap)* | macOS updates |

The JS engine is always as fresh as your OS — websites keep working
without waiting for a new browser release.

## Key properties

- **Low memory** — no bundled Chromium; a thin host plus the shared
  system engine (compare: an Electron app carries its own copy).
- **Fast cold start** — nothing to unpack or initialize except the OS engine.
- **Portable** — bookmarks, history, session and settings live in `data/`
  next to the app: carry them on a USB stick. If the app directory is
  read-only, it silently falls back to `~/.config/lred-browser`.
- **Private** — zero telemetry, no accounts, no background services.
  History is local and capped (500 entries by default, 0 disables).
  Search engine is your choice: DuckDuckGo (default), Google, Yandex,
  Bing, Startpage.
- **Ad-free by default** — a built-in ad blocker running on the
  uBlock Origin filter lists (EasyList, EasyPrivacy, uBlock filters,
  AdGuard RU — ~184 000 rules bundled, auto-refreshed weekly). Rust
  engine (same one as Brave) with a pure-Python fallback. Toggle with
  the **AB** toolbar button; right-click it to force a filter refresh.
- **Keyboard-first** — full shortcut set, see below.

## Features (v1.2.0)

Ad blocker on uBlock Origin lists (network rules + cosmetic filtering,
no flash on page load) · tabs (reorder on GTK, middle-click to close) · omnibox with honest
URL-vs-search detection (hosts, IPv4, IDN, localhost:port) and live
suggestions (bookmarks, history, search row) · bookmarks bar with star
toggle · lazy session restore (active tab loads immediately, the rest on
first click) with 30 s autosave · downloads · zoom · link-under-cursor
status line · per-engine search.

| Shortcut | Action |
|---|---|
| `Ctrl+T` / `Ctrl+W` / `Ctrl+Tab` | new tab / close tab / next tab |
| `Ctrl+Shift+T` | reopen last closed tab |
| `Ctrl+1..9` | switch to tab by number (9 = last) |
| `Ctrl+L` | focus omnibox (select all) |
| `Ctrl+D` | toggle bookmark |
| `Alt+←` / `Alt+→` | back / forward |
| `F5` / `Esc` | reload / stop |
| `F11` | full screen |
| `Ctrl+ +` / `Ctrl+ -` / `Ctrl+0` | zoom in / out / reset |
| `Ctrl+wheel` | zoom |

## Run from source

> Or grab the ready-made portable **exe** (Python and WebView2 SDK
> bundled, no install) from the Releases page — source zips live there too.

**Windows** (WebView2 runtime ships with Windows 10/11; SDK DLLs are
included in `libs/`):

```
pip install pythonnet
python main.py
```

**Linux** (Debian/Ubuntu):

```
sudo apt install gir1.2-webkit2-4.1 python3-gi python3-gi-cairo
python3 main.py
```

Optional: pass URLs on the command line — `python main.py example.org`.

## Architecture

```
main.py ──► lred_browser/
            ├── paths.py, settings.py, bookmarks.py,   ← core: pure Python,
            │   history.py, session.py, omnibox.py        69 unit tests
            ├── linux_shell.py    GTK3 + WebKit2GTK (4.1/4.0)
            └── windows_shell.py  WinForms + WebView2 (pythonnet, STA thread)
```

The engine never lives inside the app; the host (tab strip, omnibox,
bookmarks) is deliberately thin. Smoke-testing is built into the app
itself: `python main.py --smoke tests/smoke.html LRedSmoke:5` loads a
page, lets JS change the title, and verifies the marker — CI checks
HTML + CSS + JS engine in one command on both platforms.

## Honest comparison

| | LRed | Electron shell | CEF app |
|---|---|---|---|
| JS engine freshness | OS-updated | pinned at build | pinned at build |
| Bundled engine size | none | ~150–200 MB | ~100+ MB |
| RAM baseline | host + system engine | + bundled Chromium | + bundled Chromium |

> Screenshot above is taken by CI itself (Xvfb, Linux job) — every green
> run proves the engine renders HTML+CSS+JS on that commit.

## Roadmap

Find-in-page · light ad blocking · macOS shell (WKWebView).

## License

MIT — same as the [LRed Music Player](https://github.com/project1rebirth/LRed-Music-Player)
family.
