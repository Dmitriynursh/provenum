<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/banner-dark.png">
    <img src="docs/images/banner.png" alt="Provenum" width="560">
  </picture>
</p>

<p align="center"><b>The data analyst that shows its work.</b><br>
Ask your Excel files and PostgreSQL. Click any number to see where it came from and whether you can trust it.</p>

<p align="center">
  <a href="../../releases/latest"><b>Download for Windows</b></a> ·
  <a href="docs/guide/en.md">User guide</a> ·
  <a href="README.ru.md">Русский</a>
</p>

![An analysis in Provenum: the answer on top, a chart below, and the passport of the selected number on the right](docs/images/hero.png)

## Why

An AI tool, a colleague or a forum answer can hand you SQL that runs, returns a number, and is wrong. A join doubled the rows. Two currencies were added together. The last day of the month was left out. Nothing fails, so nobody notices until the meeting.

Provenum is built around that problem. It does not only compute an answer. It checks how the answer was computed and tells you what it could not verify.

## Every number has a passport

Click a number and read, from top to bottom:

- **what was counted**, in words, not just in SQL;
- **the exact query**, always visible and editable;
- **the period and filters** that were really applied;
- **the checks** that passed, failed or could not run;
- **the assumptions**, such as "month is taken from the order date, you have not confirmed this";
- **the source** and how fresh its data is.

The mark next to a number tells you its state at a glance: checked, has a caveat, not checked, or do not use. If the query, the data or your answers change, the number is marked outdated until you recalculate it.

<p align="center"><img src="docs/images/passport.png" alt="The passport of a number" width="420"></p>

## What it looks for

- repeated rows in the data
- rows multiplied or lost in a join
- different currencies or units added together
- balances summed over days as if they were sales
- a period with the wrong boundaries, or on the wrong date column
- results cut off by a limit

Provenum studies a table the first time you use it, not your whole database up front, and asks what it cannot decide for you, one question at a time. It shows what the numbers would be under each answer *before* you choose. You answer once, and every check in the project takes it into account. Rules it cannot learn from the data, such as "cancelled orders do not count", you can write down in your own words for the model to follow.

![A question about the data, with the effect of each answer](docs/images/knowledge.png)

## Dashboards that do not bend the numbers

Describe the dashboard you want, and the model proposes a list of charts. Nothing changes until you agree, and one click undoes a whole reply. Then refine it in words: "break it down by region", "make it bars". No model? Build it by hand.

Build a chart right on the dashboard: pick a table, what to count, how to split it and how to show it. Unsuitable chart types stay visible and say why. Keep related charts on separate pages of one dashboard, adjust colors, labels, axes and a goal line, and choose one of three styles for the whole program. Filter by any column, click a bar to select it everywhere, drill down by date, compare with the previous period, a year ago or a plan, and present it full screen.

The same care applies here:

- open the rows behind a number and see whether they add up to it;
- a filter that cannot be applied safely to a tile is not applied, and the tile says why;
- pivot totals appear only when they can be calculated correctly;
- amounts in different currencies never share an axis;
- an unfinished month is compared with the same number of days, not with a full one.

![Building a chart on a dashboard page, with its settings on the right](docs/images/dashboard.png)

## Your data stays with you

- Files and projects live on your computer. There is no account, no cloud and no telemetry.
- PostgreSQL is opened read-only, and every query is checked before it runs.
- AI is optional. Use a key from Anthropic, OpenAI or DeepSeek, a free model on your own machine (Ollama, LM Studio), or any server that speaks the OpenAI protocol. Switch between them next to the question box.
- External tools over MCP are off by default. Every call asks for your consent and shows what will be sent.
- For each source you choose what the model may see: structure only, group totals, or a few rows. You can hide columns and read the exact text before anything is sent.
- A journal keeps every request to the model and its cost, and you set spending limits.

![What the model is allowed to see](docs/images/sources.png)

## No AI? Still useful

Without a model you get SQL analysis over files and PostgreSQL, checks, passports, charts, dashboards, and export to HTML and Excel. You can also build a whole dashboard from one table in a few clicks. The model adds plain language: ask a question or describe a dashboard. Point it at the tables you mean, and it reads only those.

## Get started

1. Download the installer from [Releases](../../releases/latest). It needs Windows 10 or 11 (64-bit), but no administrator rights and no internet connection.
2. Windows may show a blue window, "Windows protected your PC", and call the publisher unknown. This is because the installer is not signed yet. Compare the file's SHA-256 with the one on the release page first (the [guide](docs/guide/en.md) shows how), then click **More info** → **Run anyway**.
3. Open the **sample project** and click a number. Its data has repeated rows on purpose, so you can see how Provenum reacts.

**Sources:** Excel, CSV, Parquet, PostgreSQL. **Languages:** English, Russian.

## What to expect

This is an early release, and we would rather tell you its limits here than have you find them.

- **"Checked" does not mean "correct".** It means the checks found no known problem. In our blind test the automatic checks flagged 14 of 60 deliberately wrong queries and raised a false alarm on 3 of 30 correct ones. Most of the rest were valid SQL answering a slightly different question. That is why the passport says in words what was counted.
- PostgreSQL has been tested on version 16. Versions 13, 14, 15 and 17 should work but have not been tested.
- Windows only for now.

If Provenum shows a wrong number and says nothing about it, please [report it](../../issues/new/choose). For this project that is the most important kind of bug.

## How it is built

A small Tauri window (Rust, React) talks to a local Python core. DuckDB computes over files in an isolated process. PostgreSQL queries run on your server. See [CONTRIBUTING.md](CONTRIBUTING.md) to build it, run the tests or add a check.

## License

[Apache-2.0](LICENSE). Components from other authors are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
