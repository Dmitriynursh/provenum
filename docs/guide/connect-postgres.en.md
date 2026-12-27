# Connecting the analyst program to your PostgreSQL database

For a database administrator who does not know us. A 10-minute read. Everything described was tested on PostgreSQL 16; for 13, 14, 15 and 17 the scripts are written from the documentation and have not been run on a server.

The three scripts (`create_role.sql`, `check_role.sql`, `drop_role.sql`) are in the `scripts/connect` folder of the repository. If you read this page inside the program, they are at the end of the page, each with a “Copy” button.

## 1. What the program does with the database

The analyst writes a question in words, the program builds a `SELECT` query, runs it and shows a number and the evidence (which query, which tables).

- It connects under **your** role, which `scripts/connect/create_role.sql` creates. You set the password yourself; it is not in the scripts.
- It opens a read-only session (`default_transaction_read_only = on`, a `READ ONLY` transaction) and runs **only `SELECT`**. Commands that change data, `COPY`, `DO` and several commands at a time are rejected by the program before they are sent to the database.
- It reads the catalogs: names of tables, columns, keys, comments, view definitions, the list of functions, operators, types and row policies. Before every query it checks the catalog “signature” (a few light queries) and takes an `ACCESS SHARE` lock on the tables of the query.
- It does not create tables, temporary tables, functions or extensions, does not change database or role settings, and writes nothing to the database (the server log holds only the ordinary records of queries).
- It saves the result of a query (including the rows that `SELECT` returned) in files on the analyst’s computer. Which information (names, totals or rows) goes further, to an external AI service, is chosen by the analyst in the program settings; ask the analyst.
- In the list of sessions it shows up as `application_name = 'analyst'`; it keeps no more than two sessions with queries and one service session in parallel.

## 2. What the program does not do

It does not change data or schema, does not call your functions by itself, does not go to other servers, does not read server files, does not bypass row-level security policies, and does not use superuser rights. If the role it was connected with can write, the program will refuse to work for the agent and say why.

## 3. Which role to create

Run `scripts/connect/create_role.sql` as the owner of the tables or as a superuser **in the right database**; before that, in the first lines of the script (the “ЧТО ИЗМЕНИТЬ” (“WHAT TO CHANGE”) block) enter the name of the role and the list of schemas the analyst may read. The script:

- creates one role: login allowed, **not** a superuser, without `CREATEDB`, `CREATEROLE`, `REPLICATION`, `BYPASSRLS`, without inheriting other roles’ rights; connection limit 6;
- sets defaults for the role: read-only, a query limit of 120 s, a lock wait of 5 s, termination of a hung transaction after 3 min;
- grants `CONNECT` on the database, `USAGE` on the named schemas and `SELECT` on their tables, views and materialized views (foreign tables and sequences are not granted; new tables are not granted automatically: run the script again with `v_reuse := true`);
- **does not touch** the rights of the PUBLIC group and of other roles, creates no objects, sets no password and does not edit `pg_hba.conf`. If a role with that name already exists, the script stops.

Then: set the password (`\password role_name`), add to `pg_hba.conf` a line for this role only and for the address of the analyst’s computer (`scram-sha-256`, preferably with TLS), and reload the configuration.

## 4. How to check it

`scripts/connect/check_role.sql` only reads. Change the role name in the first line and run it. You get a table: 16 requirements with the answer “yes” or “NO” and an explanation of what a “NO” threatens; below it, findings in the database itself (`SECURITY DEFINER` functions, foreign servers, custom operators, casts, domains with checks, custom operator classes, row policies, dangerous extensions) and ready commands (as text only). Run it after creating the role and after every serious change of the database.

## 5. What remains a risk even with such a role

**Mainly: the role reads everything you grant it.** Data from the granted schemas reaches the analyst’s computer. If you want to hide personal data: grant not tables but views without those columns (remove the tables from `v_schemas` and grant `SELECT` on the needed views manually).

**Functions in your database.** In PostgreSQL the right to call a function belongs by default to **everyone** (the PUBLIC group), and **it cannot be taken away from one role**: rights add up, and there is no prohibition for a single role (the same in 13–17). We tested this on 29 ways of calling a function with a side effect (writing a file, a notification, writing through another connection) bypassing our program, directly in a read-only session: with ordinary rights 27 worked (the two remaining ones, reading foreign tables, are not granted by the script); with `EXECUTE` revoked from PUBLIC on the functions of the schema, 8 remained (the comparison functions of your own operator class with `ORDER BY … USING`). Read-only mode stops writes to tables, but it does not stop a function writing a file, `NOTIFY`, or work through other connections (`dblink`, foreign servers). If your database has no functions of its own (`check_role.sql`: rows 11–12 “yes”), there is no risk. If it does, **you decide**:

1. **Leave it as it is.** Acceptable if your functions are harmless when called by a foreign role and none is `SECURITY DEFINER`. The program itself rejects calls to functions that are not on its safe list.
2. **Revoke `EXECUTE` from PUBLIC on your functions and grant it to the roles that need them.** This **changes the rights of all database users** and may break other programs: anyone who called a function without an explicit right will get `permission denied`. The script does not do this. The order: write down the current rights (`SELECT proname, proacl FROM pg_proc …`), form a group of roles that need the functions, grant them `EXECUTE`, then revoke it from PUBLIC, and check the applications. Ready commands for `SECURITY DEFINER` functions are printed by `check_role.sql` (section “В”, a Cyrillic letter).
3. **Give the analyst a separate database or a replica** with only the needed views. The most reliable option: on a hot replica data cannot be changed. But your function can write a file to the replica’s disk or reach another server there too; in a separate database without your functions this risk does not exist.
4. **Keep the functions in a schema without `USAGE` for our role.** Tested: a direct call `schema.function()` is rejected. But a call through a function from an allowed schema and a domain check from an allowed schema **pass**. This is half of a protection, not a replacement.

**Temporary tables (`TEMP`) and `CREATE` on schema `public`.** The same design: the right belongs to PUBLIC and cannot be taken from one role. `TEMP`: the program and read-only mode do not let `CREATE` commands through, so the risk is small; it can only be removed for everyone: `REVOKE TEMP ON DATABASE name FROM PUBLIC` (it will break programs that create temporary tables). `CREATE` on `public`: in PostgreSQL 15 and newer PUBLIC does not have this right; in 13 and 14 it does: `REVOKE CREATE ON SCHEMA public FROM PUBLIC` (it may break programs that create objects in `public`).

**What the role sees besides the data.** The names of all objects in the database, function texts and view definitions (if a password is in them, it is visible; `check_role.sql` looks for such words), the list of other databases and sessions (the text of other people’s queries is hidden).

**Limits that the role can lift itself.** Settings on roles (read-only, query time) are defaults: a session can change them with `SET`. The program does not send such commands, but they are not a hard lock. Only the connection limit of the role and the rights are hard.

**Locks.** The program takes `ACCESS SHARE` on the tables of the query and holds it until the end of the query: by default no longer than 60 seconds (the program’s query time limit), with a lock wait of 2 seconds. If at that time you run `ALTER TABLE` on the same table, your command waits until the query ends (up to a minute), and new reads of this table queue up behind it. This is ordinary PostgreSQL behaviour for any long read; the program does not make it worse, but you will notice it. To look and to cancel:
`SELECT pid, now() - query_start AS длится, state, left(query, 80) FROM pg_stat_activity WHERE application_name = 'analyst';` and `SELECT pg_terminate_backend(pid)`. Load: no more than two queries at a time; a heavy query is limited by time, but it may use the processor to the limit.

**The window between the check and the query.** If in the same fraction of a second you change domain constraints, types or casts, there is a theoretical possibility that the query will run a new version of your function; the result is not returned in that case. It is real only when such objects change often.

## 6. How to remove it

`scripts/connect/drop_role.sql` (the role name in the first line), in **every** database where the role was granted rights; in the last one the role is dropped entirely, with its settings. The script closes the role’s open sessions, removes all its rights and stops if the role owns something (it does not delete what is not its own). Then remove its line from `pg_hba.conf`. Tested: after removal the rights of all other roles stayed exactly as they were before the role was created.
