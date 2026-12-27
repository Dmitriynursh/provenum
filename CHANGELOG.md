# Changelog

## 0.5.0

Dashboards are now built where you look at them:

- "Build a chart" right on a dashboard: pick a table, what to count, how to split and how to show it. No analysis and no AI model needed. The tile changes at once and keeps the same checks, passport and SQL
- The chart type is chosen by icons. A type that does not suit the data stays visible, with the reason
- No separate edit mode: a pencil on the tile opens its settings, a click on a bar still selects data
- A chat on the dashboard (needs a connected model): describe the whole dashboard or a change to one tile. Several changes come as a list to approve; tiles pass the same checks; one click undoes a reply and keeps what you changed since
- Several pages in one dashboard, with a shared period and filters; exports contain all pages
- "Undo" after deleting a tile or a page

A new look:

- Three styles to choose from in Settings: Signal, Night and Column. They apply to every screen, the charts and the HTML report
- Colored icons for sections and chart types
- A more compact window, and a zoom from 80 to 150% (Ctrl +, Ctrl −, Ctrl 0)
- Color sets checked for color-blind readers, a main tile, tile sizes by one click, duplicating a tile

Projects and dashboards made in 0.2.x to 0.4.x open as before.

## 0.4.1

Fixes for numbers that could be wrong or stale:

- After "Refresh", tiles with a click selection or a drill-down are recalculated instead of keeping the old numbers
- A click on a chart split into series now selects the value that was clicked
- A pivot cell and a map no longer add up different currencies, or averages; the reason is written instead
- A waterfall that goes below zero is drawn correctly
- Order by value, "Show no more than" and "Other" use all rows, not the first 200
- A filter is no longer applied to a query that counts rows without a match: that number used to become zero

Other fixes:

- "Show rows" works for time with a time zone and for subqueries with some of the columns, and never shows a hidden column under another name
- The dashed line of the previous period is drawn again
- One outdated tile setting no longer prevents saving the whole dashboard
- Axis limits, goals, rules and a plan can be typed in without errors; "horizontal bars" can be turned off
- Going back to an earlier click selection no longer leaves old numbers

## 0.4.0

First public release.

- Chart settings on the right, in an analysis and for a single dashboard tile: colors, labels, legend, axes, number format, order, a goal line and coloring rules
- New chart types: bars and line, funnel, waterfall, histogram, map, pivot table with correct totals only
- Dashboard filters by any column. A tile that a filter cannot apply to says so and why
- Click a bar to select it on the other tiles, drill down by date, and open the rows behind a number, matched against that number
- Compare with the previous period, the same period a year ago, or a plan
- Quick periods such as "7 days" and "This month"; the dates move when you click "Refresh"
- A tile you add to a dashboard is calculated at once, without refreshing the others
- Title and text tiles, full screen for one tile, and a presenting mode
- Amounts in different currencies are drawn as separate charts instead of sharing one axis
- Fixed: tables in the HTML report rounded numbers to two decimals; now every digit is kept
- Projects made in 0.2.x and 0.3.0 open as before

## 0.3.0

- Choose the data yourself: the "Data" button or `@` in the question. The AI then reads only the tables you picked
- Build a dashboard from one table without AI: measures, period and breakdowns are suggested, you adjust them
- Actions next to every table: ask, view the first rows, start an analysis, build a dashboard, add to favorites
- Tables your role cannot read are marked "No access" before you ask, with a ready text for the administrator
- When access is missing, the AI answers from table and column descriptions at once instead of retrying and spending tokens
- Change the user and password of a connected database without connecting it again
- Delete, rename and copy analyses and dashboards; deletion can be undone, numbers included
- Empty dashboards, tile names of your own, and a choice of dashboard when you add a chart
- Activity report in Settings: times and error codes only, no table names, queries or data
- Fixed: units such as m3 and column names such as gas_m3 were taken for numbers in an answer
- Projects made in 0.2.x open as before

## 0.2.1

- Connecting a database no longer studies it. A table is studied the first time an analysis, a dashboard or the AI needs it, and only that table
- Studying large tables is much lighter: links are found with joins, very large tables are read by sample, and there is an overall time limit
- Every table shows whether it has been studied. If something did not work, you see what, and results based on that table are marked "Not checked"
- Fixed: the "Sources" screen went blank with a PostgreSQL database
- One broken screen no longer takes down the whole window
- PostgreSQL form: ordinary fields first, the connection string is optional, and a line that is not a connection string is pointed out
- Projects made in 0.2.0 open as before and keep their results

## 0.2.0

- Analyses over Excel, CSV, Parquet and PostgreSQL, with SQL always visible
- A passport for every number: what was counted, query, period, checks, assumptions, source
- Checks for repeated rows, joins that multiply or lose rows, mixed currencies and units, balances, period boundaries
- Questions about your data, showing how each answer changes the numbers
- Your own rules about the data, in plain words, for the AI to follow
- Dashboards, and export to HTML and Excel
- Optional AI with your own key or your own server, privacy levels per source, spending limits and a journal
- Resizable side panels, dark and light themes, three text sizes, English and Russian
