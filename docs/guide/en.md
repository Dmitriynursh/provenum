# Provenum: user guide

Provenum calculates from your data and shows where every number comes from. It runs on Windows 10 and 11 (64-bit) and reads Excel, CSV, Parquet and PostgreSQL. Your data stays on your computer.

The guide is organised by task, not by button. Names of buttons and screens are taken from the English interface.

**Contents**

1. [What it is, and a 5-minute try-out](#1-what-it-is-and-a-5-minute-try-out)
2. [Installing and updating](#2-installing-and-updating)
3. [Your own files](#3-your-own-files)
4. [A PostgreSQL database](#4-a-postgresql-database)
5. [Analysis: steps, period, parameters, chart, table, SQL](#5-analysis-steps-period-parameters-chart-table-sql)
6. [How to read the marks on numbers](#6-how-to-read-the-marks-on-numbers)
7. [Knowledge: questions about your data](#7-knowledge-questions-about-your-data)
8. [Dashboard](#8-dashboard)
9. [Export](#9-export)
10. [The AI model](#10-the-ai-model)
11. [Panels, shortcuts, text size, themes, language](#11-panels-shortcuts-text-size-themes-language)
12. [Where your data lives, backup, moving, removal](#12-where-your-data-lives-backup-moving-removal)
13. [FAQ and error messages](#13-faq-and-error-messages)
14. [What the program cannot do](#14-what-the-program-cannot-do)

---

## 1. What it is, and a 5-minute try-out

### What it is

You ask a question about your data, for example “how much revenue in April”. The program runs a query and shows a number. Every number has a **passport**:

- the query that calculated it;
- the period and the filters;
- which checks passed and what they found;
- which assumptions the program made;
- the source, and when it was calculated.

The program only reads. It never changes your file and never writes to your database.

**An AI model is optional.** It is needed only for questions in words, and those work on files as well as on PostgreSQL. Sources, queries, checks, charts, passports, knowledge, dashboards and exports work without a model (section [10](#10-the-ai-model)).

You do not need SQL to read finished calculations and passports. To write your own calculation without a model you do need SQL.

### The sample project in 5 minutes

“Rentals” is a made-up bike rental. You need no model and no internet. The data has repeats on purpose: some rides are written twice, as after a repeated export.

1. Start Provenum.
2. On the first screen, under “Where to start”, click “Sample project”. The first time the project takes longer to prepare, up to a minute. The program tells you it is starting.

   ![The first screen](img/en/start.png)

3. The start of the project opens with the heading “What shall we calculate?”. The “Recent” block lists two ready analyses, “Rentals: first analysis” and “Why June fell”, and the dashboard “Rentals for the period”. The same analyses and the dashboard are in the list on the left. The “Data” block lists three sample sources: “Stations”, “Rentals”, “Repairs”.

   ![The start of the sample project](img/en/home.png)

4. Click “Rentals: first analysis”. The steps run top to bottom. First come four main numbers (“Revenue”, “Rides”, “Average ride price”, “Average ride, min”), then the chart “Rides and revenue by month”, the numbers “Total for the period”, “Rides without repeats”, “Revenue without repeats” and others. Numbers have a dot next to them. [Section 6](#6-how-to-read-the-marks-on-numbers) explains what the dot means.

   A step opens with its result: a chart or a table. The “SQL” tab opens by itself only when there is no result yet or the query returned an error.

   ![An analysis with marks on numbers](img/en/analysis.png)

5. At the top of the analysis one line carries a caveat about the repeats. Under it are buttons with the possible answers and the total for each. Do not answer yet.
6. Click the number in the step “Total for the period”. The passport “Where the number comes from” opens on the right.

   ![A number passport](img/en/passport.png)

7. Read the passport from top to bottom:
   - **The number and the verdict**, for example “Trust with a caveat”.
   - **Calculation.** What was calculated, the period, the filters applied, the query text.
   - **Checks.** “Total for the period” has a caveat from the check “Rows counted more than once”: the table has fully repeated rows and the query does not remove them, so records and amounts are counted twice.
   - **Source.** The tables and the time of the calculation.
8. Under the check, click “Answer”. A question opens about repeated rows in the table “Rentals”, with two options: “count repeats once (they are export duplicates)” and “count all rows (they are different records)”. Pick one. The same questions are collected on the “Knowledge” screen ([section 7](#7-knowledge-questions-about-your-data)).

   ![The question about repeats on the “Knowledge” screen](img/en/knowledge.png)

9. After your answer, the calculations it touches are marked “Out of date”. The program recalculates nothing by itself. Click “Recalculate” in the card that appears.
10. Open the passport again. It tells you what changed after your answer. Compare the steps “Total for the period” and “Revenue without repeats”.

What matters: **your answer does not rewrite your query.** The number in a step stays the same until you change the query. The marks and verdicts change. If you answered “count repeats once”, “Total for the period” (repeats not removed) gets a caveat that the numbers are overstated, while “Revenue without repeats” stays clean. If you answered “count all rows”, it is the other way round: “Total for the period” is accepted as it is, and “Revenue without repeats” gets a caveat that the number does not follow your answer, because it removes repeats.

To see it for yourself, open the step “Revenue without repeats” and its “SQL” tab: the repeats are removed by a `SELECT DISTINCT *` subquery.

The sample project is stored in the `Documents\Provenum` folder next to your own projects ([section 12](#12-where-your-data-lives-backup-moving-removal)).

---

## 2. Installing and updating

### Installing

1. From the release page download two files: the installer `Provenum-0.6.0-setup.exe` and the checksum file `Provenum-0.6.0-setup.exe.sha256`.
2. Check the checksum (below). It takes a minute.
3. Run the installer. The Provenum setup window opens. You need neither administrator rights nor internet.
4. Windows may show a blue window, “Windows protected your PC”. More about it below.
5. Click “Install”. To choose another place, click “Folder and shortcuts”: there are “Install folder” (the “Change…” button) and the box “Desktop shortcut”. By default the program goes to `%LOCALAPPDATA%\Provenum`.
6. Wait for “Done” and click “Open Provenum”. The first start is slower than the next ones: the program prepares a place for calculations.

The installer uses the Windows display language. The language of the program itself is set in settings ([section 11](#11-panels-shortcuts-text-size-themes-language)).

### The blue Windows window: what it is and what to click

The installer does not have a digital publisher signature yet: the project has no paid signature. So Windows (SmartScreen protection) may show “Windows protected your PC” and say the publisher is unknown.

What this does and does not mean:

- Windows does not know the publisher and does not know the file. That does not mean the file has a virus.
- A missing warning would prove nothing either, and the presence of a warning does not prove harm.
- You can verify one thing: the file you have is the same as the file the author published. That is what the SHA-256 checksum is for.

The order:

1. Check the checksum with the command below.
2. If the result is `True` and you trust the place you downloaded from, click “More info” in the blue window, then “Run anyway”.
3. If the result is `False`, do not run the file and download it again.

### Checking the SHA-256 checksum

Next to the installer on the release page there is a file with the checksum: the same name as the installer plus `.sha256`. Download both files into one folder. Open PowerShell in that folder and run one command (use your own file name):

```powershell
(Get-FileHash .\Provenum-0.6.0-setup.exe -Algorithm SHA256).Hash -eq (Get-Content .\Provenum-0.6.0-setup.exe.sha256).Split(' ')[0]
```

- `True`: the file matches what the author published. You can install it.
- `False`: do not run the file. Download it again.

If there is no `.sha256` file, print the sum with `Get-FileHash .\Provenum-0.6.0-setup.exe -Algorithm SHA256` and compare it with the sum on the release page.

This protects you from a damaged or swapped file during download. If the release page itself was swapped, the comparison cannot help. So download only from the official project page.

The installer also checks itself on start. If the file is damaged, it says “The file is damaged” and installs nothing.

### Updating

1. Close Provenum. The installer never closes the program itself: it may hold unsaved changes. If the program is open, the installer says “Close the program and setup will continue by itself”.
2. Run the new installer over the old version. The button says “Update” instead of “Install”, and the text says “Updating from version … to …. Projects and settings are kept.”
3. Click “Update”.

**What is kept:** your projects (`Documents\Provenum`) and your settings. The new installer puts the program in the same folder. The model key and database passwords live in the Windows credential store and an update does not touch them.

Good to know:

- If a newer version is already installed, the installer refuses: “A newer version is already installed”.
- An older version cannot open a project made by a newer one: “The project was created by a newer version of the program. Update the program.”
- The program does not update itself. A new version is installed with a new installer.

### Silent install (for administrators)

`Provenum-0.6.0-setup.exe /S /D=folder` installs without a window (`/D=` goes last, without quotes). `/NS` creates no shortcuts, `/VERIFY` only checks the file.

### Removing

1. Open Windows “Settings”, “Apps”, find Provenum and choose to uninstall it.
2. The uninstall screen has a box to delete the application data. If you tick it, the model key and the database passwords are removed from the Windows credential store, and the settings in `%APPDATA%\Provenum` are removed from the disk.

The projects folder `Documents\Provenum` is never deleted, with or without the box.

---

## 3. Your own files

Supported: `.xlsx`, `.csv`, `.tsv`, `.txt` and `.parquet`. The old `.xls` format cannot be read. If you pick such a file, the program says: “The old Excel format (.xls) cannot be read. Open the file in Excel, choose “Save as” and the type “Excel Workbook (*.xlsx)”, then load the new file.” The program never changes your file: it reads it and makes a working copy inside the project.

### Create a project from files

1. On the first screen click “Files”. Or click “New project”.
2. Enter the “Project name”.
3. Choose the “Project time zone”. It defines where days and months begin and end. You can change it later in project settings ([section 11](#11-panels-shortcuts-text-size-themes-language)).
4. Drop files into “Drop Excel, CSV or Parquet files here”, or click “Choose files”.

   ![New project](img/en/new-project.png)

### The file wizard

For every file the screen “How to read the file” opens. The program guesses the settings itself and asks about what it cannot decide for you.

![How to read the file](img/en/file-wizard.png)

1. Check the settings at the top. For Excel these are “Sheet” and “Row with column names” (0 means the file has no names). For CSV also “Encoding”, “Delimiter” (“Tab” is there too) and “Decimal mark” (“Comma (1,5)” or “Dot (1.5)”).
2. Look at “What it looks like”: the first rows as the program will read them.
3. Read “Oddities in the file”. Questions marked “Your answer is needed: without it a number may change or rows may be lost” are mandatory. Until they are answered, “Add the file” does not load the file: the program takes you to the first such question (“Answer the marked questions”). Questions marked “You may skip this” or “For your information” can be left.
4. In “Columns and their types” clear “Include” for columns you do not need. Correct the “Name” and the “Type” if needed.
5. Click “Add the file”. If you chose several files, the next one opens by itself. A file you do not need can be skipped with “Skip the file”.
6. The project opens at once. The program studies a table by itself the first time an analysis or a dashboard needs it ([how this works](#when-a-table-is-studied)).

### What the wizard asks

These are the questions the program has. The choice is always yours.

| Situation | What the program asks |
|---|---|
| Dates like `05/03/2024` fit both day-month and month-day | Which order. Otherwise months get mixed up. The question shows what each option looks like |
| Dates in the file use both orders at once | The column stays text. Fix the file |
| A number with a comma or a dot followed by exactly three digits (`1.234`) | Thousands or a fraction. A wrong guess is off by 1000 times |
| A numeric column holds `-`, `n/a`, `NULL` | Treat such values as empty |
| Numbers in brackets `(1 234,50)` | Read brackets as a minus |
| Values with a percent sign | Read `12%` as 12 or as 0.12 |
| “Total” and “Grand total” rows | Drop them or keep them: otherwise they would be dropped or counted twice |
| A two-row header | How many rows the header takes |
| A first row made of numbers or dates | Are these column names or data |
| A number and a unit in one cell (`100 kg`, `$5`) | Split into a number and a unit, or keep as text |
| Values that do not fit the column type | Put such rows aside in a separate error file, or keep the column as text |
| Rows shorter than the header, an unclosed quote | Pad with empty values, skip the rows, or load as read |

Columns with codes (leading zeros, long numbers) stay text, so `001` does not become `1`. Hidden rows and columns of Excel are **read**; the program says so in “Oddities in the file”. Merged cells are repeated in every cell of the area. Formulas without a saved value are read as empty: open the file in Excel and save it.

### Several sheets

The wizard reads one sheet at a time, chosen in the “Sheet” field. If a workbook has several sheets, the source name is built by default from the file name and the sheet name, so sheets of one workbook do not clash.

To add a second sheet of the same workbook:

1. Open “Sources” and click “Add”.
2. Choose the same workbook.
3. In the “Sheet” field pick another sheet and click “Add the file”.

If a source with that name already exists, the program answers “A source with this name already exists.” and offers a free name.

### Add files to a project, replace a file with a new one

- Add a file to an existing project: the “Sources” screen, the “Add” button, then the same steps as above.
- Replace a file with a new export: on the “Sources” screen pick the source and click “Replace the file”. Choose the new file.
  - If the columns are the same, the program says “File replaced”.
  - If the shape of the file changed, the window “What changed in the file” opens: a sheet was not found, a column disappeared or appeared, columns are in another order, a column has another type. Click “Accept changes” or “Keep as it was” (then the data stays unchanged).
  - If the data changed, calculations based on the file get the mark “Out of date”: click “Recalculate out-of-date steps” in the analysis.
- If the file was moved or deleted, the source shows “File not found”. Click “Choose the file again”.

You will find the table name for queries on the “Sources” screen: it is built from the file name in Latin letters (Cyrillic is transliterated).

---

## 4. A PostgreSQL database

The program only reads. It opens a read-only session and runs only `SELECT`. But what protects your database first of all is the **role** you connect with. So ask your administrator to create a separate read-only role for the program.

The instruction for the administrator and three ready SQL scripts open inside the program, without a network: [Connecting the analyst program to your PostgreSQL database](connect-postgres.en.md). Inside the program you open that page from the link in this guide. The scripts are at the end of the page, each with a “Copy” button. The guide opens from the “User guide” button in “Settings” and from the “⋯” menu next to the project name.

### Connecting

1. On the first screen click “PostgreSQL database”. In an existing project open “Sources”, “Add”, then “Connect a PostgreSQL database”.
2. Fill in “Server address”, “Port”, “Database”, “User”, “Password”. If your administrator sent you a single line such as `postgresql://user@host:5432/database`, paste it below into “Connection string”: the fields fill themselves in, and its password moves to the “Password” field and does not stay in the string. This line is optional.
3. Choose the “Secure connection”: “No protection”, “If the server supports it”, “Required” or “Required, verify the certificate”. If you can, pick one of the last two.
4. Click “Check the connection”. The program checks step by step: the server responds, read only, reading the list of tables.

   ![Connecting a PostgreSQL database](img/en/postgres.png)

5. If the role is allowed to change data, a warning appears: “This role is allowed to change data”. It is better to connect with another role. The button “How to create a read-only role” shows commands for your administrator. If you cannot change the role, tick the agreement “Connect with this role anyway”.
   - The program changes nothing by itself, but protection then rests on the rights of the role.
   - **Questions to the model do not work on such a role.** Your own queries do run.
6. In “Database extensions” the program lists extensions. “Known and safe” ones are used; others only if you click “Trust”. Do not trust what you do not know.
7. In “Which tables to connect” tick the tables you need (there are “Find a table”, “Select all”, “Clear all”).
8. Enter the “Source name” and click “Connect”. The project opens at once.

The password goes to the Windows credential store. It never reaches the project, the journal or the passports, and it is never shown again. If the password is lost or changed, the source shows “Password needed”: click “Enter the password again”.

### When a table is studied

When you connect, the program reads only the names of tables and columns and their types. **It does not touch the data itself and puts no load on the database.**

A table is studied the first time it is needed: you ran a step, refreshed a dashboard or asked the model. The program finds its key, dates, units, repeated rows and links to the other tables of the same query. All other tables stay untouched. The first run therefore takes longer and shows “Reading table … for the first time”; after that queries run straight away. Everything is done with `SELECT` queries, and very large tables are read by sample. Questions about the data appear on the “Knowledge” screen.

The “Sources” screen shows the state of every table:

- **Not studied yet.** You can do nothing, or click “Study now” so that the first run is quick.
- **Studied**, and when. If the data or the columns changed a lot, click “Study again”: only tables that were already studied are read again.
- **Studied only partly.** Open the table to see what did not work. Results based on it are shown, but marked “Not checked”. “Try again” makes another attempt and allows more time.

Source states: “Ready”, “Password needed”, “Not responding”, “Being studied”, “File not found”.

### What you can do with a table

On the “Sources” screen point at a table and its actions appear.

- “Ask”: the project start opens with the table already chosen (a model is needed).
- “View rows”: the first 100 rows as they are. The table is not studied and nothing is sent to the model.
- “Build a dashboard”: a dashboard from this table without a model ([section 8](#8-dashboard)).
- “New analysis”: an analysis with a ready query to this table.
- The star, “Add to favorites”. Favorite tables come first here and when you choose data. A whole group (schema) can be marked too.

### A table marked “No access”

You see the name but cannot read the table: your role has no such right. You cannot ask about it or choose it either. Click “How to get access”: the program prepares a text for the database administrator. It grants reading only. Once the right is granted, the mark disappears by itself within ten minutes. There is no need to connect the database again.

### Change the user and password

The source, the “⋯” menu, “Change the account”. Enter the new user and password. The server and the database stay the same, and analyses, knowledge and dashboards are kept. The program checks the new account first: if it cannot sign in, everything stays as it was.

Queries have limits: by default 60 seconds per query and 1,000,000 rows in a result. Change them on the “Sources” screen in “Query limits”.

---

## 5. Analysis: steps, period, parameters, chart, table, SQL

An **analysis** is a set of steps. A step is one query with a result (a chart, a table or a number) or a note. Steps go top to bottom, and a later step can build on an earlier one.

### Start an analysis

- Without a model: on the project start click “New analysis without a model” (when a model is connected the button is called “New analysis”). Then “Add a query” or “Add a note”.
- With a model: write a question in the field on the project start ([section 10](#10-the-ai-model)).

The “⋯” menu at the top right, or next to the name in the list on the left:

- “Rename”.
- “Make a copy”: steps, queries, parameters and charts. The conversation and your “This is fine” marks are not copied, and results have to be calculated again.
- “Delete”. If tiles of this analysis are on dashboards, the program names those dashboards: the tiles will stop updating. Right after a deletion “Undo” brings everything back, numbers included.

A step can be renamed too: the step’s “⋯” menu, “Rename the step”. The same menu has “Up”, “Down”, “Delete”. A deletion can be undone with `Ctrl+Z`.

### Write a query

1. In a step click “Edit the query”. The “SQL” tab opens.
2. Write a `SELECT` query. The program does not run other commands: “This query cannot be run”.
3. Choose the “Source”: “Files on this computer” or one of your databases. A step reads one source. Tables of files and databases cannot be joined in one query.
4. Click “Run” or press `Ctrl+Enter`. `Ctrl+Enter` runs the selection or the whole query.
5. “Format” tidies the text. “Check the query” looks for remarks without running the query.
6. If a run takes too long, click “Stop”.

For files the query is read by DuckDB, for a database by PostgreSQL. Table and column names are on the “Sources” screen. If a query returns an error and a model is connected, there is a “Fix with AI” button.

### The period: the last day is included

The bar at the top of an analysis has a button with the dates of the period. Click it: the “Parameters” window opens. The dashboard has the same button.

1. In “from” enter the start of the period.
2. In “to” enter the **last day of the period**. It is included.
3. If “to” is before “from”, the program warns: “Fix the period: the last day cannot be earlier than the start”. The calculation will not start.
4. If data exists only up to some date, a note appears next to it: “data is available only until …”.

After you change the period the steps are marked “Out of date”. Click “Recalculate out-of-date steps”.

**For those who write SQL.** The period is used in a query as `{{period.start}}` and `{{period.end}}`. The query receives the first day **after** the period. If you pick 1 to 30 April, `{{period.end}}` is 1 May. So the condition is written like this:

```sql
WHERE ride_date >= {{period.start}} AND ride_date < {{period.end}}
```

Under the query field the program shows what `{{period.end}}` equals in your case. In the passport the period is described in words: “from … to …. The last day is included.”

### Parameters

A parameter is a value that you change without editing the query. Write `{{name}}` in a query: when you run it, the program adds the parameter to the analysis by itself. A name uses Latin letters, digits and `_` and starts with a letter: `{{branch_2}}`. Types: “Period”, “Choice from a list”, “Number”, “Text”, “Yes or no”.

A parameter value is never pasted into the query text. It is passed separately.

![Period and parameters](img/en/period.png)

### One caveat at the top

If numbers have a caveat that depends on your answer to a question, it is shown **once**, as a line at the top of the analysis. Under it are buttons with the possible answers, each with the total you would get. Steps do not repeat it in their own yellow strips: the other checks are in the “Checks” list inside the step.

### Chart, table, SQL

A step has three tabs: “Chart”, “Table”, “SQL”. A step opens with its result, and the “SQL” tab opens by itself only when there is no result yet or the query returned an error. A result of a single number is shown as a large number.

- **Chart.** The step’s “⋯” menu, “Chart settings”. The settings open on the right: the chart type, columns, order, colors, labels, number format, goal. Details are in [section 8](#8-dashboard).
- **Table.** “Filter on screen” and sorting work on screen only: the calculation and the numbers in passports do not change. Selected rows are copied with `Ctrl+C`; there are also “Sum of the selection” and “Pin the first column”.
- **SQL.** The query text and the buttons described above.

Clicking a number in a table or a bar in a chart opens its passport. The button “To dashboard” under a step sends the result to a dashboard ([section 8](#8-dashboard)).

### An incomplete week or month on a chart

If the period runs past the date where data ends, the last week or month is incomplete, and such a “dip” is easy to take for a decline. On a chart such a point is marked: the dot is empty, the line to it is dashed, and a line of explanation stands under the chart. If the period has not ended yet (it is December and you look at months), the bar is pale and labelled “in progress”. Future periods, such as next year’s plan, are not marked. Next to the period the program also says “data is available only until …”.

### The result is too large

If the result was cut by the row limit, the program warns: “The result was cut by the row limit. This number is right only for the rows shown.” Narrow the query or raise the limit in “Sources”.

---

## 6. How to read the marks on numbers

Every number has a **source dot** next to it. A state differs by shape, not only by colour. The word for the state is written in the passport and in the top bar of an analysis.

| Mark | Dot | What it means | What to do |
|---|---|---|---|
| **Checked** | full | The checks passed and there is no known reason to doubt it | Open the passport and make sure the period, the filters and the query answer your question (see below) |
| **With a caveat** | half | The number was calculated, but a check found a reason it may not be what you meant | Read the caveat in the passport. If there is an “Answer” button, answer. Or fix the query following the hint under the caveat. If it is fine as it is, click “This is fine” |
| **Not checked** | empty | The program could not check; the reason is written next to it | Read the reason. Check the number another way or simplify the query. It does not mean the number is wrong |
| **Do not trust** | crossed out | The checks proved the number is wrong. It is shown for reference | Fix the query following the hint. Before adding it to a dashboard and before an export the program asks again: “Do not trust this result” |
| **Not calculated** | crossed out | The query did not run; the reason is next to it. There is no result | Read the reason. Click “Run the query again”, fix the query or click “Fix with AI” (if a model is connected) |
| **Accepted by you** | full with a ring | There was a caveat, you read it and clicked “This is fine”, giving a reason | Nothing. The mark goes away if you change the query |
| **Out of date** | empty | After the calculation the query, the period, the data or your answer to a question changed. The number is the old one | Click “Recalculate” on the step or “Recalculate out-of-date steps” at the top of the analysis. Until then you cannot judge the number |

Two things to know:

- **“Do not trust” and “Not calculated”** are different. The first: there is a number, but it is known to be wrong. The second: there is no number.
- **“Out of date”** does not lift a ban. A number that was “Do not trust” stays so until you recalculate.

> **“Checked” does not mean that the program calculated what you wanted.** The checks look for known traps: counting rows twice, losing rows in a join, mixing currencies, wrong period boundaries and others. They do not know which question you asked. A query can be flawless and still answer another question: a wrong period, a wrong date, a wrong filter, a wrong table. Always read “Calculation” in the passport: the period, the filters and the query text.

### Which checks exist

The passport shows each check by name:

- “Query protection”: the query only reads. This check cannot be marked “This is fine”.
- “Calculation isolation”: file calculations run in a protected Windows environment.
- “Rows counted more than once”: fully repeated rows, rows multiplied by a join.
- “Join key and record version”.
- “Rows lost in a join”.
- “Outer join turned inner”.
- “Period”: wrong boundaries, a period that was not applied.
- “Main date”: a table has several dates and the query took a different one from the one you meant.
- “Units and currencies”: different units added or compared.
- “Balances and turnovers”: quantities that cannot be added (balances, shares, unit prices) were added.
- “Aggregate over an aggregate”: an average of averages and the like.
- “Ranking and row limit”: the row count is cut by `LIMIT` or by the row limit, and the total depends on it.
- “Validity periods and record versions”: the table has validity periods or versions and the query did not restrict them.
- “Time zone and days”.

Some checks work from the query text, some from the data. If a check cannot parse a construct, it says “Not checked” with the reason, not “Checked”.

### Assumptions

A passport may have a block with assumptions. These are assumptions of the program that you have not confirmed: for example, which date is the main one. Confirm them on the “Knowledge” screen or with “Answer the question” at the bottom of the passport.

---

## 7. Knowledge: questions about your data

The “Knowledge” screen shows what the program has understood about your data: which tables and columns exist, what the key is, which date is the main one, what units numbers are in, how tables are linked. What is confirmed applies to every calculation in the project.

![The “Knowledge” screen](img/en/knowledge.png)

### Questions

When the program cannot decide, it asks. The number of questions waiting for you is shown on the “Knowledge” button on the left. Questions come one at a time: “Question 1 of N”. The model can also ask such a question right in the conversation: your answer is saved here and you are not asked again.

1. Open “Knowledge”.
2. Pick an answer. Under the options the program shows how each one changes the number: the total for every option.
3. Click “Answer: …”. If no option fits, click “In my own words”. That text is read by the model but does not change the checks.

### Adding knowledge yourself

Write down the rules the program cannot learn from the data. You can do it even before connecting any data.

1. Open “Knowledge” and click “Add knowledge”.
2. Write in your own words what should be known. For example: “Revenue is counted without returns” or “Branch 7 was closed in March”.
3. Choose what it is about: the whole project, a table or a column. Click “Save”.

The entry appears first in the list, marked “Added by you”. You can correct and delete it. The model reads these entries with every question, so keep them short: up to 1000 characters each. Two caveats:

- **The checks of numbers do not take free text into account.** If the program has asked a question with options, answer it: the checks do use that answer.
- At the “Schema only” sending level these entries are not sent to the model. An entry about a hidden column is never sent.

### What the questions look like

Examples: “Table … has several dates (…). Which one defines the period?”, “Is it a repeated export? How to count totals and rows?”, “Are these the same objects entered twice?”.

### How an answer changes calculations

1. The answer is saved in the knowledge. The calculations it touches get the mark “Out of date”.
2. The program **recalculates nothing by itself.** Click “Recalculate”. The button “Go to the affected calculations” shows which ones are affected.
3. Recalculating runs the queries as they are written. The checks and the marks on numbers change. The passport says: “After the answer: was “…”, now “…”” or “The number is the same after the answer; the verdict changed”.
4. The program does not rewrite your queries. If you answered “count repeats once” and the query does not remove them, the number stays the same but gets a caveat. A person or the agent has to fix the query.

### Changing your mind

- In “Already answered” click “Change” and pick another option. Or click “Undo the answer”: the question returns to the list unanswered.
- In the “Everything known” table each fact has actions: “Confirm”, “This is wrong” (the fact gets the status “Rejected”), “Correct” and “Restore”. Filters: “All”, “Confirmed”, “Assumption”.
- Fact statuses: “Assumption”, “Verified on data”, “Confirmed by you”, “Rejected”, “Out of date”.

After any change you need “Recalculate”.

---

## 8. Dashboard

A dashboard is made of tiles: charts, numbers, tables and notes. You can build a tile right on the dashboard or take it from an analysis. A dashboard can have several pages.

### Build a dashboard from a table (no model needed)

1. Click “Build from a table” on the left or on the project start and choose a table. Or on the “Sources” screen: the table’s “⋯”, “Build a dashboard”.
2. The program studies the table and suggests what to calculate: measures, a date with a step and a period, breakdowns. What matters about the data is written at the top, before you build. For example: “The measure is stored in different currencies, so the numbers are split by currency”.
3. Adjust the choice and click “Build”.

You get an ordinary analysis and a dashboard: the queries are visible and editable. One “Undo” removes it all.

![Building a dashboard from a table](img/en/build.png)

### Build a dashboard in words

You need a connected model ([section 10](#10-the-ai-model)). Its requests cost money; your spending limits apply.

1. Click “New dashboard” and enter a name. In the field “Describe what you want to see” write, for example: “Amount by month, top 10 stations, comparison with last year”. If you know where the data is, choose the table with the “Data” button.
2. The list “Proposed changes” appears on the right: which charts, from which table and what they calculate. **The dashboard stays as is until you agree.** Untick what you do not need, or write in the field what to correct.
3. Click “Apply”. The tiles are calculated and pass the same checks as the ones built by hand.

![The list of changes in the dashboard chat](img/en/chat.png)

Then write what to change: “break it down by district”, “make it bars”, “move the table to a second page”, “remove the last chart”. The “Chat” button at the top opens the chat.

- **About one tile:** the pencil on the tile, the “Chat” tab. The request is about this tile.
- **A single change** is applied at once. Several changes, and any removal, come as a list first.
- **“Undo the changes of this reply”** takes back everything the reply did. What you changed yourself afterwards stays, and the program names those tiles.
- **Numbers:** the model does not write them into tiles or titles; a query calculates them. The query is on the “Query” tab, and every number has a passport.
- If the request cannot be done, the model says why.

### An empty dashboard

“New dashboard” on the left or on the project start. Enter a name. The empty page shows what you can do: “Build a chart”, “Take from an analysis”, “Write a query”, “Text or heading”. The “Add” button at the top has the same.

### Build a chart on the dashboard

You need neither an analysis nor a model.

1. “Add”, “Build a chart”, choose a table. If the table has not been studied yet, the program studies it first.
2. The settings open on the right. **“What to count”**: a column and an action (sum, average, distinct values and others) or the number of rows. Up to three measures.
3. **“How to split”**: over time (day, week, month and so on) and by one or two columns.
4. **“How to show”**: the chart type is chosen by its icon. A pale type does not suit this data; point at it or click it, and the reason is written below.

The tile changes at once. If the current type does not suit the new breakdown, the program picks another one and says what it changed and why. Checks, the number passport and the query are the same as in an analysis step. The query is on the “Query” tab. If you edit it by hand, the buttons are turned off for this tile.

![Building a chart on a dashboard](img/en/tile.png)

### Add something ready

- “Add”, “Take from an analysis”: pick a step. Steps without a result are not listed.
- Or in a step with a result click “To dashboard” and choose which one.
- “Add”, “Write a query”: your own `SELECT`. A single number is shown as a number at once.

### Pages

- “Add”, “Add a page”, or “+” next to the tabs. What you already had stays on the first page.
- “⋯” at a tab: rename, move, duplicate, delete. “Undo” right after a deletion brings the page back with its tiles, and what you did after the deletion stays.
- The period and the filters are shared by all pages.
- The HTML report and the Excel file contain all pages.

### Work with a dashboard

- “Refresh” runs all tiles again. If some tiles did not refresh, the others are shown and old numbers are marked. The time of the last refresh is written next to it; in a narrow window it is in the button’s tooltip.
- The period of a dashboard is set with the dates button in the top bar, the same as in an analysis. Next to it is “Data up to …”. The period applies to tiles that use it. After you change the period, a filter or a comparison, the tiles are calculated again by themselves. Until the new numbers are ready, the old ones are marked “Out of date”.
- A tile that a shared parameter does not apply to is marked “… not applied”.
- If tiles have a caveat with a question, it is shown once, as a line at the top of the dashboard, with the possible answers.
- Click a number in a tile: its passport opens. For a bar or a point of a chart use the right button, “Where this number comes from”. A tile has the same mark as its step.
- There is no separate edit mode. Point at a tile: drag it by the dots at the top, resize it by the corner, and the pencil opens its settings. With the keyboard, arrows move a tile and `Shift` with arrows resizes it.
- The title of a tile is changed at the top of its settings. The name of the step in the analysis stays the same.
- The tile menu “⋯” has “Duplicate”, “Change” (opens the tile’s analysis with the conversation, the step attached to the question), “Open the analysis of the tile …”, “Remove the tile …”.
- A result marked “Do not trust” is added to a dashboard only after confirmation: “Add anyway”.

![Dashboard](img/en/dashboard.png)

### Set up a chart

The same settings are available in two places:

- **In an analysis:** the step’s “⋯” menu, “Chart settings”. The look is saved in the step and applies wherever the step is shown without its own look.
- **On a dashboard:** the pencil on a tile. The “Chart” tab has the data and the type, “Look” has the size, colors, labels, numbers, a goal and a comparison, “Query” has the query text. The change affects only this tile. “As in the analysis” brings back the common look of the step.

Changes show at once and are saved by themselves; “Undo” brings back the previous value. Settings change only the look: the number, the state mark and the caveats stay. What is not available for this data is not hidden, the reason is written next to it.

![Chart settings](img/en/editor.png)

| Group | What is in it |
|---|---|
| Data | the chart type, which columns to show, the order, “Show no more than”, “Other” |
| Size | “Small”, “Medium”, “Large”, “Full width”; “Main tile” makes the most important one stand out |
| Column labels | your own words instead of technical names in the legend, the tooltip and table headers. The database name is shown when you hover over the header |
| Appearance | color sets and the color of each series, value labels, the legend, axis titles and limits, horizontal bars |
| Numbers | decimal places, abbreviation to thousands and millions, a share as a percentage, your own unit if the program does not know it |
| Goal and coloring | a goal line and the rules “greater”, “less”, “between” with a color and a sign |
| Comparison | only on a dashboard, see below |

- A color belongs to a value, not to a place: a filter does not repaint the other series.
- Bars and areas start at zero, otherwise their length misleads. A line may start elsewhere; a note under the chart says so.
- “Other” exists only for values that can be added up. There is none for averages and shares.
- Order by value and “Other” use all rows if there are no more than 10,000. Otherwise the order of the query stays and a note under the chart says so.
- The full number is always in the tooltip and in the passport.
- Amounts in different units or currencies are drawn as separate charts, one under another.

### Chart types

Number, line, bars, stacked bars, area, points, pie, table, heat table, and also:

- **Bars and line.** If the units differ, or are unknown while the values are far apart, you get two charts with a common time axis. The program never draws two value axes on one chart.
- **Funnel.** Stages go in the order of the query, with the share of the first and of the previous stage.
- **Waterfall.** What a total is made of. If the data has a row with the total, choose it in “Row with the total”: the program compares the sum and reports a difference.
- **Histogram.** How the values of one numeric column are spread.
- **Map.** Needs a “Country” column (a code or a name in English or Russian) or “Latitude” and “Longitude”. Places that were not recognised are listed under the map. If the data has different currencies, or a country has several rows with averages, the map is not drawn and the reason is written. The map is for overview and is not evidence of borders.
- **Pivot table.** Choose rows, columns and a value. Totals are shown only if they can be calculated correctly; otherwise the reason is written.

### Filters

The “Filter” button at the top of a dashboard. Choose a column and values. A filter selects table rows before the calculation, so tiles are calculated again. It is saved with the dashboard.

If a filter cannot be applied to a tile, the tile says “filter does not apply” and why. Most often the tile reads another table or its query is too complex: the program does not apply a filter unless it is sure that the meaning of the query is kept.

### Select by a click, drill down, see the rows

- **A click on a bar** selects that value on the other tiles. “Selected by click” appears at the top; “Reset” removes it. The selection is temporary: it is not saved and disappears when you leave the dashboard.
- **The right button on a bar or a point** opens a menu: select, drill down, show rows, “Where this number comes from”.
- **Drilling down** works by dates: year, quarter, month, day. The path is shown above the tile, “Back” returns.
- **“Show rows”** opens the table rows a number was calculated from. Under them the program says whether the rows match the number. For complex queries rows do not open, and the reason is written.

The same with the keyboard: the tile’s “⋯” menu, “Tile values…”, “Actions” in each row.

### Compare with a previous period or a plan

The pencil on a tile, “Look”, group “Comparison”. There are “With the previous period”, “With the same period a year ago” and “With a plan” (a number or the value of a step).

A number gets an arrow, a percentage and a difference; a line gets a dashed line of the previous period. If the period is not over yet, the same number of days is compared, and this is written next to it. The percentage is not shown if the earlier value was zero or the sign changed. For shares the difference is shown.

### Quick periods

In the dates button: “Today”, “7 days”, “This month”, “Previous quarter”, “12 months” and others. The dates are always visible. On a dashboard the program remembers the choice: “Refresh” moves the dates to today, opening the dashboard does not change them. In an analysis the same buttons fill in the dates once.

### Titles and explanations

“Add”, then “Text or heading” or “Section title”. Double-click a text to edit it. These are a person’s words: such tiles have no check mark, only the label “Text”.

### Show on a screen

- One tile on the full screen: the icon at its title. `Esc` returns.
- The whole dashboard without panels: the “Present” button at the top. `Esc` or “Leave presenting” returns.

![A dashboard being presented](img/en/present.png)

### Rename, copy, delete

The “⋯” menu in the top bar of the dashboard or next to its name on the left. A copy shows the same steps; you can change its tiles without touching the first dashboard. Deleting a dashboard keeps the analyses. “Undo” right after a deletion brings the dashboard back.

Exporting a dashboard: the “Export” button ([section 9](#9-export)).

---

## 9. Export

You can export an analysis or a dashboard: the “Export” button at the top of the screen. The “Export” window opens.

![The export window](img/en/export.png)

1. Choose the “Format”: “HTML report” or “Excel tables”.
2. Read “What goes into the file”: a list of tables with the number of rows and columns, and the file name. Below are the warnings (data is out of date, a result was cut, a number has a caveat, and so on). The first warning is visible at once, the others are under “More warnings: N”.
3. If your sources have hidden columns, the switch “Include hidden columns in the file” appears. It is off by default. Do not turn it on if the file goes to other people: “The file can later reach anyone”.
4. Click “Save the file” and choose a place.

There are no other formats (CSV, PDF, Word).

### HTML report

One file. It opens in any browser, without a network and without the program. Inside:

- the export date, the time zone, the date the data runs to, the period, the project name;
- result tables and charts looking the same as on the screen, and the titles and texts of a dashboard. A long table under a chart is folded, open it with the line “Table: … rows”;
- the filters of a dashboard and, next to numbers, the comparison with a previous period or a plan;
- the state of each number and its caveats;
- the number passport under the fold “Where numbers come from”: what was calculated, the source, the calculation time, tables, filters, assumptions, parameters, the query text.

A selection made by a click is temporary and does not go into the file.

The file has no scripts and no external addresses. It does not reach the database: the numbers are as of the export date. HTML includes **the first 5000 rows** of each table; the program warns you in advance.

### Excel tables

- Each step (tile) goes to its own sheet. Numbers stay numbers. All result rows are included (within the query row limit).
- The sheet “Where numbers come from” has one row per step: the title, the state, the reason, what was calculated, the source, the calculation time, the time zone, the period, the tables, the filters, the assumptions, the parameters, the query, the freshness, and for a dashboard also the filters and the comparison.
- A data sheet has a “State” column on the right.
- Text that begins with `=`, `+`, `-`, `@` is written as text: a formula from the data will not run. Whole numbers longer than 15 digits and dates before 1900 are written as text so that Excel does not distort them.

### Hidden columns

A hidden column is a column you forbade to show to the model (the “Sources” screen, the switch “Visible to model”). By default there are no hidden columns: mark columns with personal data yourself. Hidden columns do not go into an export until you turn on the switch above.

### If a number is “Do not trust”

Before an export the program asks “Do not trust this result”. Click “Cancel” or “Export anyway”.

---

## 10. The AI model

The model answers questions in words and builds an analysis for you. It works on files as well as on PostgreSQL. Without it everything else works ([below](#without-a-model-what-works)).

### Connect a model

1. Open “Settings”, the “Model” block. Choose whose model to use:

   | Card | What you need |
   |---|---|
   | “Anthropic”, “OpenAI”, “DeepSeek” | A key from the provider’s account. The address is filled in for you |
   | “On my computer” | A running program with a model: Ollama, LM Studio and similar. No key and no prices, and data stays on the computer |
   | “Another address” | The address of a server that understands OpenAI-style requests, for example `https://api.example.com/v1`. A key if the server asks for one |

2. Enter the “Key”. It is kept in the Windows credential store, one per connection, and never shown again. For a model on your computer click “Find on this computer” instead.
3. Click “Show provider’s models” and tick the ones you will use. This is free: only the key is sent. You can also type a name yourself.
4. If the program does not know the price of a model, it asks for three prices in dollars per million tokens: “Input tokens”, “From cache”, “Output tokens”. Without prices spending cannot be counted and the model does not work. For your own server there is “It is my own server, nothing to pay”.
5. Click “Save” and **set the spending limits** (below).
6. Click “Check” next to the model. **For a paid model this is a real paid request.** It is small and contains no project data. The program asks you to confirm: “Paid check”.

   ![Model settings](img/en/settings-model.png)

You can have several connections, each with several models. The setting and the key of the previous version carry over by themselves. “Edit” changes a connection; the “⋯” menu deletes it together with its key. If you change the address to another server, enter the key again: the saved one is not sent there.

### Choose the model for a question

The model name is shown next to the question field. Click it and pick another one: it will answer the next questions. Below each answer you see which model answered.

### Spending limits

The “Costs” block has two limits:

- “Limit per question, $”: 0.50 by default. When spending on one question reaches the limit, the agent stops.
- “Limit per month, $”: 20 by default. Spending this month is shown as “Spent … of …”.

When spending is close to a limit, the program warns: “Spending is close to the limit”. When a limit is reached the agent stops: “The per-question spending limit was reached” or “The monthly spending limit was reached”. What was done is saved. You can “Change the limit” and click “Continue”.

You pay the model provider. The program counts spending from its price list or from the prices you entered, but the provider’s bill may differ.

### Ask a question

1. On the project start, or in the “Conversation” panel on the right, write a question. `Enter` sends, `Shift+Enter` adds a line.
2. Choose the mode:
   - “Ask”: the agent only answers.
   - “Work”: the agent adds steps to the analysis.
3. If the project has both a database and files, the agent works with one source per question and asks which one.
4. While the model writes, you see a draft. Numbers in it are replaced by grey bars: they appear once the program has checked them. After the answer the work log folds into the line “Done in …”, which you can open.
5. The agent may propose a change to your step. It stays in the conversation until you click “Accept” or “Reject”. Nothing changes unless you accept it.
6. The agent may ask you a “Question from the agent”. Answer with an option or in your own words.
7. You can stop a run with “Stop”. What was done is saved.

The model remembers the conversation: after an answer you can simply write “now by month”. It sees up to six earlier questions and answers of this conversation. It does not repeat numbers of earlier answers from memory, it calculates them again.

![The conversation](img/en/talk.png)

**Edit a question.** Point at your question and click the pencil. The earlier version folds, it does not disappear. Steps added by the earlier answer stay in the analysis: delete the ones you do not need.

**Ask about the answer itself.** You can write “why did you take this date?” or “what does this measure mean?”. The model answers without a calculation, and a note above the answer says that the data was not queried.

**Copy an answer.** The button below an answer copies it as plain text together with the numbers.

**Several questions at once.** Open analyses and dashboards are shown as tabs at the top. You can ask in one and move to another: the tab shows that an answer is in progress, ready or waiting for you. The model answers one question at a time. If one answer waits for your decision, the others go on.

### Commands in the question field

Type `/` at the start of the field. The commands “overview”, “compare”, “why” and “check” insert a ready question that you can edit before sending. “tables”, “file” and “model” open a choice. On a dashboard there is its own command, “build”.

### Ask about a file

Drag an Excel, CSV or Parquet file into the window or click the paper clip next to the question field. The usual [file wizard](#3-your-own-files) opens. After it the file is a source of the project and is already selected for the question.

### Say which tables to use

If you know where the data is, show it to the program: it will not search the whole database.

- The “Data” button under the question field. Search by name, description or column, tick one or more tables and click “Done”.
- Or type `@` and the beginning of a name in the text, then pick the table with the arrows and `Enter`.

The chosen tables are shown above the text; a cross removes one. The agent reads **only them**. When nothing is chosen you see “Whole source” and the agent looks by itself. Tables of one question come from one source.

![Choosing data](img/en/pick.png)

### What exactly is sent to the model

Everything that is sent goes to the model provider (or to the address of your server). The send level is set for each source on the “Sources” screen, in the “What the model sees” block. The default is “Totals”. All three levels work.

| Level | What is sent |
|---|---|
| “Schema only” | Table and column names and types. The model sees no numbers, not even row counts. Only you see the results of its queries |
| **“Totals”** (default) | The schema and totals by group where there are at least 5 records. Individual records are not sent |
| “Rows” | Up to 50 result rows of any query of the model, individual records included. Hidden columns are never sent |

![What the model sees](img/en/sources.png)

At the “Totals” level the following is sent:

- your question and the course of the conversation, including up to six earlier questions and answers. Earlier answers are sent only if they were made at the same or a stricter send level and the source has no hidden columns;
- in the dashboard chat: titles and settings of tiles, pages and the period. The numbers shown are not among them;
- the schema: table and column names, types, an approximate row count, comments, plus the knowledge about the data and the questions to you that have no answer yet (at the “Schema only” level these are left out);
- the result of the model’s query: **only** if the program proved that it is totals by group with at least 5 records in each group (up to 50 rows). Otherwise the model gets only the number of rows and the column names;
- project notes: the file `PROJECT.md` in the project folder (where you write in your own words what the tables mean and which rules are mandatory; edit it in any text editor), the knowledge you added yourself, and your “In my own words” answers to questions about the data;
- messages of checks (numbers stay in them only for such totals) and errors without values from the data.

The real text of a send is visible on the “Sources” screen: the block “An example of what will be sent” is built by the same code as a real send. Nothing is sent when you look at it. If the example could not be built, the reason is shown instead.

### External tools

You can connect programs and services to the agent over the MCP protocol: a reference book, a wiki, a task tracker. Nothing is connected at first.

1. “Settings”, the “External tools” block, “Connect”. Enter the command of a program on this computer or the address of a service.
2. Click “Check and show tools” and turn on the ones you need. All new tools are off.
3. When the agent wants to call a tool, the program shows what will be sent and asks for consent: once, until the end of the answer, or not at all.

A program on your computer runs with your rights, so connect only what you trust. Keys are kept in the Windows credential store. At the “Schema only” level external tools do not work. Numbers from them do not count as verified and do not get into answers. If a server changes the description of a tool, the tool turns off until you turn it on again.

### Notifications

If the program window is not in view, Windows tells you that an answer is ready or that the agent is waiting for your decision. The notification contains no question text and no numbers. Turn it off in “Settings”, the “Notifications” block.

### The journal

The “Journal” screen keeps every question to the model: when it was asked, how many data queries were made, how much time and money it took. Click a question and the “Full text of the sends” appears on the right: everything sent to the model, word for word. The journal is stored in the project. Spending for the month is shown at the top.

![The journal](img/en/journal.png)

### Without a model: what works

Sources, SQL queries, checks, charts, passports, knowledge and questions to you, dashboards and exports all work. Only the conversation with the agent is missing: in its place there is the button “New analysis without a model”. While there is no model, the question field on the project start is not shown; there is one line instead: “To ask questions in words, connect a model.”

---

## 11. Panels, shortcuts, text size, themes, language

### Panels

The window has a left panel (the project: analyses, dashboards, “Sources”, “Knowledge”, “Journal”, “Settings”), a middle area and a right panel (the conversation, a number passport or hints of the screen).

- Change a panel’s width by dragging its edge. A double-click on the edge restores the usual width. Drag it all the way and the panel hides.
- Hide and bring back a panel with the button in the top bar: “Left panel” and “Right panel”.
- The width is remembered. The middle is never narrower than 460 points: in a narrow window the right panel hides by itself.
- The window can be narrowed down to 1024 by 680 points.

### The guide inside the program

This guide opens without a network. The “⋯” menu next to the project name has “User guide” (and “Show the folder”). There is also a “User guide” button in “Settings”, and `Ctrl+K` finds it.

### Shortcuts

| Keys | Action |
|---|---|
| `Ctrl+K` | “Find or run”: search for a screen, an analysis, a project or an action |
| `Ctrl+N` | New question (the project start) |
| `Ctrl+Tab`, `Ctrl+Shift+Tab` | Next and previous tab |
| `Ctrl+W` | Close the tab |
| `Ctrl+/` | The list of shortcuts in “Settings” |
| `Ctrl+B` | Show or hide the left panel |
| `Ctrl+Alt+B` | Show or hide the right panel |
| `Ctrl+J` | In an analysis: show or hide the conversation |
| `Esc` | Close the number passport |
| `Ctrl+Z` | Undo the last change of the project |
| `Ctrl+Shift+Z` or `Ctrl+Y` | Redo |
| `Ctrl+Enter` | In the query editor: run the selection or the whole query |
| `Enter` / `Shift+Enter` | In the question field: send / new line |
| `/` and `@` | In the question field: commands and choosing a table |
| `Ctrl+C` | In a table: copy the selected rows |
| `Esc` on a dashboard | Shrink a tile, leave presenting |
| Arrows, `Shift` with arrows | On a dashboard, when a tile handle is focused: move a tile / resize it |
| `Ctrl` and `+`, `Ctrl` and `−`, `Ctrl+0` | Zoom the whole program in, out, back to normal |

`Ctrl+Z` and `Ctrl+Y` do not act while the cursor is in an input field. There are also undo and redo buttons in the top bar of an analysis. The program remembers the last 200 changes of a project.

### Style, zoom, text size, language

Open “Settings”, the “Appearance and language” block.

- “Text size”: “Normal”, “Larger”, “Large”.
- “Style”: “Signal” (light, blue), “Night” (dark), “Column” (magazine-like, red). The style applies to all screens, charts and the HTML report. “Switch to Night with the Windows dark theme” follows the system. The sun or moon button in the top bar turns Night on and brings the previous style back.
- “Zoom”: from 80 to 150%. It changes the whole window at once, which helps on a small screen.
- “Language”: “Русский” or “English”.

![Style, zoom and language](img/en/styles.png)

### Project time zone

“Settings”, the “Time and period” block (a project must be open). The time zone defines where days and months begin and end. If you change it, numbers may change and steps get the mark “Out of date”. The program asks: “Recalculate the steps now?”

---

## 12. Where your data lives, backup, moving, removal

### Where things are

| What | Where |
|---|---|
| Projects | `Documents\Provenum\<project name>` |
| Program settings, the project list, model settings, model spending | `%APPDATA%\Provenum` |
| The model key and database passwords | The Windows credential store. They are not in the project files |
| The program itself | `%LOCALAPPDATA%\Provenum` (unless you chose another folder) |

A project folder holds `project.yaml` (sources and settings), the folders `analyses`, `dashboards`, `knowledge`, `sources`, `checks`, and a service folder `.local`. `.local` holds the working copies of tables from your files, the calculation results, the journal of model requests and the change history used for undo.

You can show a project folder in Explorer: the “⋯” menu next to the project name, “Show the folder”. On the first screen the same is in the “⋯” menu of every project in the list. If Explorer cannot be opened, the program copies the folder path to the clipboard.

### Backup

1. Close Provenum.
2. Copy the whole project folder (with `.local`) to another place.

Database passwords and the model key are not in the copy: they are in the Windows credential store.

### Moving to another computer and restoring from a copy

1. Install Provenum on the other computer ([section 2](#2-installing-and-updating)).
2. Copy the whole project folder to that computer, to any place.
3. On the first screen click “Open a project folder…” (its caption: “A folder moved from another computer or restored from a backup”) and pick the folder. If it has no `project.yaml`, the program answers: “There is no Provenum project in this folder. Choose the folder that contains project.yaml.”
4. The project appears in the list. Knowledge, analyses, dashboards and the journal come with the folder.

What is left to do by hand:

- **Trust.** The program remembers which projects it trusts in its own settings, not in the project folder. On the new computer the project is not trusted. The project start shows a warning and the button “Trust the project”. Look at what the project is and click it. Until you do, calculations, dashboard refresh, export, and adding files and sources do not run.
- **Database passwords.** They stayed in the Windows credential store of the old computer. The source shows “Password needed”: click “Enter the password again”.
- **The model key and model settings.** They are kept in `%APPDATA%\Provenum`, not in the project. Enter them again in “Settings”.
- **Source files.** The program remembers the path of the original file. If the file is not at that path on the new computer, the source shows “File not found”: click “Choose the file again”.

### Remove a project from the list

In the “⋯” menu of a project on the first screen choose “Remove from the list”. **The project files are not deleted:** the folder stays where it is, and you can open it again with “Open a project folder…”. Along with the entry the program forgets that it trusted this project.

### Delete a project completely

The program does not delete project folders. Delete the folder in Explorer. The project list then shows “The project folder was not found. It may have been moved or deleted.” with the buttons “Try again” and “Remove from the list”.

### Uninstalling the program

See [section 2](#removing). Projects in `Documents\Provenum` stay.

---

## 13. FAQ and error messages

### FAQ

**Does the program send anything to the internet?**
Only requests to your own model, and only as much as you chose in “Sources” (section [10](#10-the-ai-model)). Until a model is connected, no data leaves your computer.

**The first start is slow.**
The first time the program prepares a place for calculations: up to a minute, and for files the first time up to a few minutes. After that it is faster.

**The number is “Checked”, but I do not believe it.**
Open the passport and read “Calculation”: the period, the filters, the query ([section 6](#6-how-to-read-the-marks-on-numbers)).

**Why did the number not change after I answered a question?**
An answer does not rewrite the query. It changes marks and verdicts. Click “Recalculate” and open the passport ([section 7](#7-knowledge-questions-about-your-data)).

**“This project was opened from a folder the program does not trust yet.”**
The program shows this for projects it did not create on this computer, for example moved ones. Until you click “Trust the project”, queries do not run, the dashboard does not refresh and export does not work. If you know where the folder came from, click “Trust the project”.

**The program does not work as it should. What do I send?**
“Settings”, “Help”, “Show the report”. The activity report has only times, durations and error codes. It has no table names, queries, questions or data. Read it and save it with “Save the report…”. The program itself does not send it anywhere.

**I want to bring back a deleted step, analysis, dashboard or source.**
Press `Ctrl+Z`.

**Where is this guide?**
In the program: “Settings”, the “User guide” button, or the “⋯” menu next to the project name.

### Errors

The texts are given as the program shows them.

**Connecting to a database**

| What it says | What to do |
|---|---|
| “The server does not respond at this address” | Check the address and port, your network and VPN |
| “The server did not accept the user name or password” | Check the password. If it is right, ask the administrator to check your rights |
| “There is no database with this name on the server” | Check the database name |
| “The server requires a secure connection” | Turn on the secure connection and check again |
| “The server did not answer in time” | It may be overloaded or blocked by a firewall. Try again |
| “The server certificate failed verification” | Do not switch the check off: ask the administrator for a correct certificate |
| “The role lacks the rights” | Ask the administrator to grant the right to read the needed tables |
| “A password is needed” | Enter the password again on the “Sources” screen |

**Queries and calculation**

| What it says | What to do |
|---|---|
| “There is an error in the query” | The place of the error is marked in the query text |
| “This query cannot be run” | The program only reads data (`SELECT`) |
| “Time is up” | The query ran longer than the limit. Narrow it or raise the limit on the “Sources” screen |
| “Too large” | Narrow the query |
| “The result is no longer stored” | Run the step again |
| “The data has no history for this” | Only the current value is stored, so a past date cannot be calculated |
| “The step has no query” | Write a query or delete the step |
| “The data changed while you were working” | Reopen the screen and repeat the action |
| “This check cannot be waived” | It cannot be marked “this is fine”: the numbers would be unreliable. Fix the query |
| “Confirm the warnings first” | Confirm the warnings or connect with another role |
| “The project is not trusted yet” | Turn on trust on the project start: “Trust the project” |

**Files**

| What it says | What to do |
|---|---|
| “The old Excel format (.xls) cannot be read” | Open the file in Excel, choose “Save as” and the type “Excel Workbook (*.xlsx)”, then load the new file |
| “The file was not found on this computer” | Choose the file again on the “Sources” screen |
| “The file could not be read” | The file is damaged or not suitable. Choose another file |
| “The program cannot read this file” | An Excel or CSV file is needed |
| “The file is empty”, “The selected sheet is empty” | Choose another file or sheet |
| “The file “…” cannot be read: another program is using it or access is denied” | Close the file in other programs (Excel) and try again |
| “The file takes too long to read and was stopped” | Try a smaller file |
| “The sheet is too large (over 60 million cells)” | Split the data into several files |
| “A source with this name already exists.” | Take the free name the program offered |
| “Calculation on files is unavailable right now” | Windows isolation is needed to read files. Restart the program |
| “An answer about the file is needed” | Answer the marked question |

**The model**

| What it says | What to do |
|---|---|
| “No model connected” | Connect a model in settings. Everything else works without it |
| “The model key is not set” | Enter the key in settings |
| “The model server rejected the key” | Open the model settings and enter the key again |
| “There is no connection to the model or the model server does not answer” | Check the internet connection and the server address in the model settings, then try again |
| “The model provider asks to wait: too many requests” | Wait a minute and try again |
| “The model provider account has no funds left or its payment limit is reached” | Top up the account with the provider and try again |
| “The provider spending limit is reached” | Raise the limit with the provider or wait for the next period |
| “The provider has no such model or you have no access to it” | Check the model name in the settings |
| “The server at this address does not answer like a model server” | Check the server address in the settings |
| “The request became too long for this model” | Shorten the question, remove pinned steps or hide tables of the source you do not need |
| “This model or server cannot call tools, and the agent needs them” | Pick another model in the settings |
| “The model has no price set” | Set the price in “Model prices”; for your own server it can be 0 |
| “The model’s answer could not be parsed”, “The model refused to answer” | Try again, rephrase the question or pick another model |
| “The per-question spending limit was reached” / “The monthly spending limit was reached” | Click “Change the limit” |

**Starting the program**

| What it says | What to do |
|---|---|
| “The program could not start” | Click “Start again” |
| “The calculation part has stopped” | Nothing is lost: your work is saved in the project. Click “Start again” |
| “Operation interrupted” | The calculation part was restarted. Run the action again |
| “The project was created by a newer version of the program” | Update the program |
| “The program and the calculation part have different versions” | Reinstall the program with the same installer |
| “Project not found” | The folder may have been moved or deleted |
| “There is no Provenum project in this folder” | Choose the folder that contains `project.yaml` |
| “Not saved: …” | Click “Save again”. The calculation will not run until this is saved |

**The sample project without data.** If you see the note “Sample files were not loaded: this computer has no full isolation for reading files”, calculation on files does not work on this computer. Reading files needs Windows isolation.

**Installation.** Installer messages: “Not enough disk space”, “No access to the folder”, “Provenum is open”, “A newer version is already installed”, “Installation did not finish”. The action to take is written in the window itself.

---

## 14. What the program cannot do

- **It works only on Windows.**
- **It does not change data.** `SELECT` only. You cannot update, delete or write back to a database or a file.
- **Of databases, only PostgreSQL.** There are no other databases.
- **Files:** Excel `.xlsx`, CSV, Parquet. The old `.xls` cannot be read; save it as `.xlsx`.
- **One step reads one source:** files on this computer or one database. A file and a database cannot be joined in one query. The agent too works with one source per question.
- **One sheet at a time.** Each sheet of a workbook is added as a separate source.
- **There is no automatic dashboard refresh and no schedules.** A dashboard refreshes with a button.
- **Export is HTML and Excel only.** HTML has up to 5000 rows per table.
- **Models:** Anthropic, OpenAI, DeepSeek, a model on your own computer, and servers you connect to the same way as OpenAI. Signing in with a subscription is not supported, you need a key.
- **Questions to the model do not work on a PostgreSQL role that is allowed to change data.**
- **It does not update itself.** A new version is installed with a new installer.
- **There is no teamwork:** projects live on your computer, with no accounts and no cloud.
- **Interface languages:** Russian and English.
- **The checks do not guarantee correctness.** They look for known traps. They do not know which question you asked ([section 6](#6-how-to-read-the-marks-on-numbers)).
- **The installer does not yet have a paid publisher signature,** so Windows warns about it ([section 2](#2-installing-and-updating)).
