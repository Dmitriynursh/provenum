# Лицензии зависимостей

Берём только разрешительные лицензии (MIT, BSD, Apache-2.0, ISC, Zlib, OFL для шрифтов). У каждого пакета, который входит
в программу, здесь есть строка: это проверяет сборка (`scripts/pack/check_core.py`). Сведения взяты с PyPI 25.12.2026;
полный список с текстами лицензий собирается в `THIRD_PARTY.md`.

| Пакет | Версия | Лицензия | Сборка для Windows, Python 3.13 | Решение |
|---|---|---|---|---|
| postgast | 0.5.0 | BSD-2-Clause | есть | берём |
| asyncpg | 0.32.0 | Apache-2.0 | есть | берём |
| duckdb | 2.0.1 | MIT | есть | берём |
| sqlglot | 30.41.0 | MIT | чистый Python | берём |
| pyarrow | 27.0.0 | Apache-2.0 | есть | берём |
| httpx | 0.29.0 | BSD-3-Clause | чистый Python | берём |
| keyring | 25.7.0 | MIT | чистый Python | берём |
| openpyxl | 3.1.5 | MIT | чистый Python | берём: чтение и запись .xlsx |
| et_xmlfile | 2.0.0 | MIT | чистый Python | берём вместе с openpyxl |
| PyYAML | 6.0.5 | MIT | есть | берём: файлы проекта, только safe_load |
| httpcore, h11, anyio, idna | 1.0.9, 0.16.0, 4.16.0, 3.22 | BSD-3-Clause, MIT, MIT, BSD-3-Clause | чистый Python | берём: зависимости httpx |
| typing-extensions | 4.16.0 | PSF-2.0 | чистый Python | берём: зависимость anyio |
| jaraco-classes, jaraco-context, jaraco-functools, more-itertools | 3.4.0, 6.1.2, 4.6.0, 11.2.1 | MIT | чистый Python | берём: зависимости keyring |
| pywin32-ctypes | 0.2.3 | BSD-3-Clause | чистый Python | берём: зависимость keyring, хранилище паролей Windows |
| protobuf | 7.37.1 | BSD-3-Clause | есть | берём: зависимость postgast |
| **certifi** | 2026.11.20 | **MPL-2.0** (файл с корневыми сертификатами) | чистый Python | **не берём.** Нужен только при разработке: `httpcore` импортирует его при загрузке. В программе и в сборке вместо него своя заглушка `analyst.models.nocertifi`, сертификаты берутся из хранилища Windows |
| pytest | 9.2.0 | MIT | чистый Python | только разработка |
| psycopg | 3.3.11 | LGPL-3.0 | есть | запасной, решением ведущего |
| **pglast** | 8.9 | **GPL-3.0-or-later** | есть | **нельзя** |
| **pg-query** | 0.29 | **GPLv3+** | нет, последний выпуск 2018 | **нельзя** |

## Окно приложения (`app/`, npm)

Версии и лицензии сверены по `package.json` установленных пакетов 26.12.2026. Столбец «Сборка» не нужен: всё это чистый JavaScript.

| Пакет | Версия | Лицензия | Решение |
|---|---|---|---|
| react, react-dom | 19.3.1 | MIT | берём |
| echarts (с zrender 6.1.0, BSD-3-Clause) | 6.1.0 | Apache-2.0 | берём, подключаем только нужные модули |
| world-atlas | 2.0.2 | ISC (данные Natural Earth, общественное достояние) | берём: контуры стран для вида «карта», лежат внутри программы, грузятся лениво, без сети |
| topojson-client (@types/topojson-client — MIT, только разработка) | 3.1.0 | ISC | берём: превращает контуры в геометрию для карты |
| @codemirror/state, view, commands, autocomplete, language, search, lang-sql | 6.x | MIT | берём |
| @lezer/highlight | 1.2.5 | MIT | берём |
| @fontsource-variable/onest | 6.0.0 | OFL-1.1 (шрифт), пакет MIT | берём, шрифт лежит внутри программы; заменил Golos Text |
| @fontsource/jetbrains-mono | 6.0.0 | OFL-1.1 (шрифт), пакет MIT | берём, шрифт лежит внутри программы |
| @tauri-apps/api | 2.13.0 | Apache-2.0 OR MIT | берём, связь окна с оболочкой |
| @tauri-apps/cli | 2 | Apache-2.0 OR MIT | берём, только сборка, в программу не входит |
| LLVM-MinGW (UCRT) | 23.1.8-20261215 | ISC; внутри LLVM (Apache-2.0 с исключением LLVM) и mingw-w64 (ZPL и общественное достояние) | берём, только сборка оболочки; в программу попадает лишь код запуска mingw-w64 |
| WebView2Loader.dll | из `webview2-com` | BSD-3-Clause (Microsoft WebView2 SDK) | берём, входит в программу |
| NSIS | из набора Tauri | zlib/libpng | берём, делает установщик |
| vite, @vitejs/plugin-react | 8.4.6, 6.4.0 | MIT | только сборка |
| typescript | 7.1.2 | Apache-2.0 | только сборка |
| vitest | 5.1.2 | MIT | только разработка |
| @types/react, @types/react-dom | 19.x | MIT | только сборка |
| ws (только мост разработки `app/dev/bridge.mjs`, в программу не входит) | 8.23.4 | MIT | только разработка |
| @playwright/test (с playwright и playwright-core, сквозные тесты `app/e2e`; браузер не скачивается, берётся установленный Edge) | 1.66.1 | Apache-2.0 | только разработка, в программу не входит |
| jsdom | 31.3.0 | MIT | только разработка: проверка, что открытые правки называются при закрытии (`app/src/ui/dirty.test.tsx`) |
| @testing-library/react, @testing-library/dom | 16.3.3, 10.4.2 | MIT | только разработка, те же тесты |

## Программа установки (`app/installer/`, Rust)

Своя оболочка установки без WebView2 и без Tauri. Версии из `app/installer/Cargo.lock`, лицензии по `cargo metadata` 26.12.2026. Все пакеты входят в exe установки.

| Пакет | Версия | Лицензия | Решение |
|---|---|---|---|
| tiny-skia, tiny-skia-path | 0.11.4 | BSD-3-Clause | берём: рисование окна (контуры, скругления, значок) |
| rustybuzz | 0.20.1 | MIT | берём: разметка текста (кернинг) |
| ttf-parser | 0.25.1 | MIT OR Apache-2.0 | берём: контуры букв, зависимость rustybuzz |
| sha2 (с digest, block-buffer, crypto-common, generic-array, typenum, cpufeatures, cfg-if) | 0.10.9 | MIT OR Apache-2.0 | берём: SHA-256 файла установки |
| windows-sys (с windows-link) | 0.61.2 | MIT OR Apache-2.0 | берём: окно и системные вызовы Windows |
| windows (с windows-core, windows-future, windows-collections и др.) | 0.62.2 | MIT OR Apache-2.0 | берём: уведомления Windows в оболочке программы; пакет и раньше входил в состав Tauri |
| bitflags, smallvec, bytemuck, arrayref, arrayvec, strict-num, log, libm, core_maths, version_check | см. `Cargo.lock` | MIT, Apache-2.0, BSD-2-Clause, Zlib; все допустимые | берём: зависимости рисования и разметки |
| unicode-bidi-mirroring, unicode-ccc, unicode-script, unicode-properties | 0.4.0, 0.4.0, 0.5.9, 0.1.5 | MIT OR Apache-2.0; у unicode-properties к ним добавлена лицензия данных Unicode-3.0 (разрешающая, как MIT) | берём: таблицы Unicode для разметки текста |
| Onest (статические начертания 400 и 600, получены из переменного шрифта и урезаны до латиницы, кириллицы и знаков) | 2021, The Onest Project Authors | OFL-1.1 (`app/installer/assets/OFL.txt`) | берём: шрифт лежит внутри exe установки; название шрифта сохранено, исходные файлы шрифта не переименованы |
| fonttools | 4.x | MIT | только разработка: `app/installer/assets/make_fonts.py` готовит шрифты, в сборку не входит |
