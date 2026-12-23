LRed Browser — portable (Windows)
=================================

Запуск: распаковать архив целиком и запустить LRedBrowser.exe.
Python устанавливать не нужно — он внутри. Движок (WebView2) — тоже не
вшит, используется системный Runtime, который уже есть в Windows 10/11.

SmartScreen: «Windows защитила ваш компьютер» — это ожидаемо: у сборки
нет платной подписи кода. Нажмите «Подробнее» -> «Выполнить в любом
случае». Сборка делается публичным CI из открытого кода репозитория
(см. workflow release.yml); проверяйте checksum в описании релиза.

Что кладётся в систему: ничего. Все данные (сессия, закладки, история,
настройки) — в профиле пользователя: %USERPROFILE%\.lred-browser

Если WebView2 Runtime всё же нет (редко: чистые LTSC/сборки без Edge):
https://developer.microsoft.com/microsoft-edge/webview2/
— «Evergreen Standalone Installer».
