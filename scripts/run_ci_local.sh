#!/bin/bash
# Локальный прогон офлайн-части CI (то же, что job «core»).
# Оболочки требуют системные движки: GTK/WebKit2 — Linux, WebView2 — Windows;
# они проверяются в GitHub Actions (smoke-режим).
# Запуск: bash scripts/run_ci_local.sh
set -u
cd "$(dirname "$0")/.."
python3 scripts/test_core.py
rc=$?
if [ $rc -eq 0 ]; then echo "ALL GREEN"; else echo "SOME FAILED"; fi
exit $rc
