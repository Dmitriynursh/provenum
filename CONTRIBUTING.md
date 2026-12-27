# Contributing

Thank you for looking under the hood. The most useful contribution is a query that returns a wrong number while Provenum stays silent. Open an issue with the query and a few made-up rows.

## Three rules

1. **Never wrong in silence.** If a check cannot decide, it answers "not checked" and says why. It never answers "clean".
2. **No false alarms for free.** A new check comes with queries it must flag and with correct queries it must leave alone.
3. **Nothing leaves the computer unnoticed.** Any text sent to a model goes through the source's privacy level and into the journal.

## Layout

| Folder | What is inside |
|---|---|
| `app/src` | the window: React and TypeScript |
| `app/src-tauri` | the desktop shell: Rust, Tauri 2 |
| `app/installer` | the installer window: Rust |
| `src/analyst/guard` | decides whether a query may run |
| `src/analyst/checks` | the checks and the passport |
| `src/analyst/knowledge` | studies the data and keeps answers |
| `src/analyst/local` | files, DuckDB, the isolated process |
| `src/analyst/sources` | PostgreSQL |
| `src/analyst/models`, `agent` | model connections and the question loop |
| `src/analyst/service` | the JSON-RPC service the window talks to |
| `bench` | practice databases and questions with known answers |

The Python package is still called `analyst`. Code comments and internal notes are mostly in Russian. Issues and pull requests are welcome in English or Russian.

## Run it

You need Windows, Python 3.13 with [uv](https://docs.astral.sh/uv/) and Node.js 24.

```sh
uv sync
cd app
npm ci
npm run dev        # the window with a stand-in service, no Python needed
```

## Test it

```sh
uv run pytest
cd app
npx tsc --noEmit -p .
npx vitest run
npm run e2e -- --trace off
```

Tests that need PostgreSQL use a separate practice server on port 5540 and are skipped when it is not running. `scripts/pg.ps1` starts one.

## Build the installer

You also need Rust with the `stable-x86_64-pc-windows-gnullvm` toolchain, and [LLVM-MinGW](https://github.com/mstorsjo/llvm-mingw) unpacked into `.local/tools/llvm-mingw`. Microsoft C++ Build Tools are not needed.

```sh
uv run --with packaging python scripts/pack/pack.py --out build/core --slim --redist
uv run python scripts/pack/build_app.py --core build/core
```

`build_app.py --test` builds "Provenum Test", which installs next to the real program and does not touch it.

## Pull requests

- One change per pull request, with a test that fails without it.
- Interface text goes into both `app/src/i18n/en.ts` and `ru.ts`.
- New dependencies must be under MIT, BSD, Apache-2.0, ISC, Zlib or OFL.
- By contributing you agree that your work is released under Apache-2.0.
