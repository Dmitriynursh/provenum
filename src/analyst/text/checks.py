"""Тексты проверок числа (src/analyst/checks): ключи общие для двух языков, параметры одинаковы (проверяет tests/text).

Каждая запись — `ключ: (русский, английский)`. Имена таблиц, колонок и куски SQL в тексты приходят параметрами и не
переводятся. В шаблонах нет голых `{{…}}`: примеры параметров запроса передаются значением. Номеров проверок («Ч-02») и имён
внутренних файлов в текстах нет: человек их не знает.
"""

from __future__ import annotations

PAIRS: dict[str, tuple[str, str]] = {}


def add(group: dict[str, tuple[str, str]]) -> None:
    PAIRS.update(group)


# --- названия проверок ----------------------------------------------------------------------------
add({
    "title_c01": ("Безопасность запроса", "Query safety"),
    "title_c02": ("Повторный счёт строк", "Rows counted more than once"),
    "title_c03": ("Ключ и версия при соединении", "Join key and record version"),
    "title_c04": ("Строки, потерянные при соединении", "Rows lost in a join"),
    "title_c05": ("Внешнее соединение стало внутренним", "Outer join turned inner"),
    "title_c06": ("Период запроса", "Query period"),
    "title_c07": ("Какая дата взята", "Which date is used"),
    "title_c08": ("Единицы и валюты", "Units and currencies"),
    "title_c09": ("Остатки и несуммируемые величины", "Balances and values that cannot be summed"),
    "title_c10": ("Агрегат поверх агрегата", "Aggregate over an aggregate"),
    "title_c12": ("Обрезанный список", "Truncated list"),
    "title_c14": ("Периоды действия и версии записей", "Validity periods and record versions"),
    "title_c15": ("Время и часовые пояса", "Clock times and time zones"),
})

# --- разбор запроса, сбои, защита ------------------------------------------------------------------
add({
    "parse_braces": ("в тексте остались незакрытые двойные фигурные скобки параметра", "the text still has unclosed double curly braces of a parameter"),
    "parse_error": ("SQL не разобран: {detail}", "the SQL could not be parsed: {detail}"),
    "parse_empty": ("в запросе нет операторов", "the query has no statements"),
    "parse_many": ("в запросе {n:оператор|оператора|операторов}, проверяется только один", "the query has {n:statement|statements}, only one can be checked"),
    "parse_not_select": ("это не запрос на чтение (SELECT)", "this is not a read query (SELECT)"),
    "parse_structure": ("структура запроса не разобрана ({kind})", "the query structure could not be analysed ({kind})"),
    "chk_not_parsed": ("Проверить не удалось: {reason}.", "Could not check: {reason}."),
    "unp_values": ("VALUES или UNNEST как источник строк", "VALUES or UNNEST used as a row source"),
    "unp_func": ("функция как источник строк", "a function used as a row source"),
    "unp_grouping": ("GROUPING SETS, ROLLUP или CUBE", "GROUPING SETS, ROLLUP or CUBE"),
    "unp_recursive": ("рекурсивный WITH", "recursive WITH"),
    "chk_unparsed": (
        "В запросе есть конструкция, которую проверка не умеет разбирать: {list}. Число не проверено.",
        "The query uses a construct the check cannot analyse: {list}. The number was not checked.",
    ),
    "fix_unparsed": ("Перепишите запрос без неё или проверьте число вручную", "Rewrite the query without it or check the number by hand"),
    "guard_missing": (
        "Защита запросов не подключена к проверкам: нельзя сказать, что запрос безопасен.",
        "Query protection is not connected to the checks, so the query cannot be called safe.",
    ),
    "guard_error": (
        "Защита не ответила ({err}): нельзя сказать, что запрос безопасен.",
        "Query protection did not respond ({err}); the query cannot be called safe.",
    ),
    "guard_deny": ("Защита отклонила запрос ({code}): {detail}", "The query was rejected by protection ({code}): {detail}"),
    "guard_ask": (
        "Защита не может решить сама ({code}): {detail}. Решать должен человек.",
        "Protection cannot decide on its own ({code}): {detail}. A person has to decide.",
    ),
    "fix_guard_ask": ("Передайте запрос человеку на решение", "Pass the query to a person for a decision"),
    "chk_data_failed": ("Проверка по данным не удалась ({err}).", "The check against the data failed ({err})."),
    "chk_not_run": ("Эта проверка не выполнялась.", "This check did not run."),
    "chk_internal": (
        "Проверка не смогла завершиться из-за внутренней ошибки ({err}): результат неизвестен.",
        "The check could not finish because of an internal error ({err}); the result is unknown.",
    ),
    "chk_unreadable": ("Знания или запрос не прочитаны ({err})", "Knowledge or the query could not be read ({err})"),
    "step_label": ("шаг «{title}»", "step \"{title}\""),
    "no_knowledge_hint": (
        "Знаний о таблицах нет (режим без знаний или таблицы не изучены).",
        "There is no knowledge about the tables (no-knowledge mode or the tables were not studied).",
    ),
})

# --- пометки о причине (короткие, вставляются в другие тексты) ------------------------------------------
add({
    "note_not_table": ("источник — не таблица, а вычисленный результат", "the source is not a table but a computed result"),
    "note_union": ("подзапрос с UNION", "a subquery with UNION"),
    "note_group_unmapped": ("группировка не по выведенным колонкам", "grouping by columns that are not in the output"),
    "note_join_inside": ("подзапрос с соединением внутри", "a subquery with a join inside"),
    "note_no_key": ("в знаниях нет ключа таблицы", "knowledge has no key for the table"),
    "note_key_wider": ("ключ шире условия соединения", "the key is wider than the join condition"),
    "note_one_to_many": ("связь «один ко многим»", "a one-to-many relation"),
    "note_period_point": ("период: одна строка на сущность на дату", "validity period: one row per entity on a date"),
    "note_single_row": ("итог одной строкой", "a single-row total"),
    "note_distinct": ("DISTINCT", "DISTINCT"),
    "note_group_by": ("GROUP BY", "GROUP BY"),
    "note_boundary_exclusive": (
        "периоды идут встык: конец одного равен началу следующего (конец не включительный), а сравнение даты с концом "
        "нестрогое (<= или BETWEEN), поэтому дата на стыке попадает в два периода",
        "periods meet end to end: one ends where the next starts (the end is exclusive), but the date is compared with "
        "the end non-strictly (<= or BETWEEN), so a date on the boundary falls into two periods",
    ),
    "note_boundary_unknown": (
        "периоды идут встык, в знаниях не выяснено, включителен ли конец периода (end_inclusive), а сравнение с концом "
        "нестрогое: дата на стыке может попасть в два периода",
        "periods meet end to end, it is not established whether the period end is inclusive (end_inclusive), and the "
        "date is compared with the end non-strictly: a date on the boundary may fall into two periods",
    ),
    "note_unconnected": (
        "источник не связан с суммируемым равенством колонок (декартово или неравное соединение)",
        "the source is not linked to the summed one by column equality (a cross join or a non-equality join)",
    ),
    "note_column_unresolved": ("не определена таблица колонки {col}", "the table of column {col} could not be determined"),
    "note_no_knowledge": ("нет знаний", "no knowledge"),
    "src_opaque": (
        "источник {side} (подзапрос с соединением, UNION или функция)",
        "source {side} (a subquery with a join, a UNION or a function)",
    ),
    "word_fact": ("факта", "the fact table"),
    "word_source": ("источника", "the source"),
})

# --- соединения: размножение строк и ключ -----------------------------------------------------------------
add({
    "fan_boundary": (
        "Периоды идут встык, строка {root} может считаться дважды: {note}.",
        "The periods meet end to end, so a row of {root} may be counted twice: {note}.",
    ),
    "fix_strict_end": (
        "Сравнивайте дату с концом периода строго: дата < конец (и дата >= начало)",
        "Compare the date with the period end strictly: date < end (and date >= start)",
    ),
    "fan_duplicated": (
        "Записи {root} повторяются, потому что {child} не уникальна по ({cols}): сумма может быть завышена. Данными это не проверено.",
        "Records of {root} repeat because {child} is not unique by ({cols}): the sum may be too high. The data does not confirm it.",
    ),
    "fix_collapse": (
        "Сверните {child} до одной строки на ({cols}) подзапросом с GROUP BY до соединения",
        "Collapse {child} to one row per ({cols}) with a GROUP BY subquery before the join",
    ),
    "fan_unknown": (
        "Не удалось определить, размножает ли соединение строки для {agg}: {note} ({what}). Если размножает, сумма завышена. {hint}",
        "Could not determine whether the join multiplies rows for {agg}: {note} ({what}). If it does, the total is overstated. {hint}",
    ),
    "fan_unknown_by": (
        "Не удалось определить, размножает ли соединение строки для {agg}: {note} ({what} по ({cols})). Если размножает, сумма завышена. {hint}",
        "Could not determine whether the join multiplies rows for {agg}: {note} ({what} by ({cols})). If it does, the total is overstated. {hint}",
    ),
    "fix_study_keys": (
        "Изучите таблицу (ключи и связи) или сравните сумму до и после соединения",
        "Study the table (keys and relations) or compare the total before and after the join",
    ),
    "part_boundary": (
        "Периоды идут встык, и строка {table} может считаться дважды: {note}. Строка факта попадёт в два периода.",
        "Periods meet end to end and a row of {table} may be counted twice: {note}. A fact row will fall into two periods.",
    ),
    "part_key": (
        "Соединение с {table} идёт по ({joined}), а ключ таблицы — ({tkey}): не хватает ({missing}). "
        "Строки могут размножиться или сопоставиться неверно.",
        "The join to {table} uses ({joined}) but the table key is ({tkey}); ({missing}) is missing. "
        "Rows may be multiplied or matched wrongly.",
    ),
    "fix_add_key": (
        "Добавьте в условие соединения с {table} равенство по {missing}",
        "Add an equality on {missing} to the join condition with {table}",
    ),
    "part_unknown": (
        "Ключ этих таблиц не известен: {names}. Не удалось определить, покрывает ли соединение весь ключ; если нет, строки размножатся и сумма завысится. {hint}",
        "The key of these tables is not known: {names}. Could not determine whether the join covers the whole key; if not, rows are multiplied and the total is overstated. {hint}",
    ),
    "fix_study_tables": ("Изучите таблицы, чтобы ключи попали в знания", "Study the tables so their keys become known"),
})

# --- период (Ч-06) --------------------------------------------------------------------------------------
add({
    "per_literals": (
        "Период «{name}» передан, но в запросе стоят даты, записанные прямо в тексте: при смене периода число не изменится",
        "Period \"{name}\" is passed, but the query has dates written directly in its text, so the number will not change when the period changes",
    ),
    "per_unused": (
        "Период «{name}» передан, но в запросе не применён: число посчитано за всё время",
        "Period \"{name}\" is passed but not applied in the query: the number covers all time",
    ),
    "per_op": (
        "Граница периода «{base}» стоит в условии вида «{op}», которое проверка не разбирает",
        "A boundary of period \"{base}\" is used in a condition of the form \"{op}\", which the check cannot analyse",
    ),
    "per_outer_only": (
        "Период «{base}» стоит только в условии внешнего соединения (ON) и не отбирает строки основной таблицы",
        "Period \"{base}\" appears only in the ON condition of an outer join and does not filter the rows of the main table",
    ),
    "per_or": (
        "Границы периода «{base}» соединены через OR: отбор пропускает почти все строки, нужен AND",
        "The boundaries of period \"{base}\" are joined with OR, so the filter lets almost every row through; use AND",
    ),
    "per_where_on": ("условии внешнего соединения (ON)", "the ON condition of an outer join"),
    "per_where_cond": ("условии", "a condition"),
    "per_unrec": (
        "Период «{base}» стоит в {where} вместе с OR, NOT, CASE или функцией: такое условие проверка не разбирает",
        "Period \"{base}\" is used in {where} together with OR, NOT, CASE or a function, which the check cannot analyse",
    ),
    "per_between": (
        "BETWEEN с границами периода «{base}» включает конец, а конец периода в период не входит: "
        "берите >= для начала и < для конца",
        "BETWEEN with the boundaries of period \"{base}\" includes the end, but the period end is not part of the period: "
        "use >= for the start and < for the end",
    ),
    "per_swap_start": (
        "Границы периода «{base}» перепутаны: начало {label} стоит со знаком «{op}»",
        "The boundaries of period \"{base}\" are swapped: the start {label} is used with \"{op}\"",
    ),
    "per_start_op": (
        "Начало периода {label} сравнивается знаком «{op}», нужен «>=»",
        "The period start {label} is compared with \"{op}\"; it should be \">=\"",
    ),
    "per_swap_end": (
        "Границы периода «{base}» перепутаны: конец {label} стоит со знаком «{op}»",
        "The boundaries of period \"{base}\" are swapped: the end {label} is used with \"{op}\"",
    ),
    "per_end_le": (
        "Конец периода {label} сравнивается знаком «<=», хотя в период он не входит: в число попадёт первый день следующего периода",
        "The period end {label} is compared with \"<=\" although the end is not part of the period: the first day of the next period gets counted",
    ),
    "per_end_op": (
        "Конец периода {label} сравнивается знаком «{op}», нужен «<»",
        "The period end {label} is compared with \"{op}\"; it should be \"<\"",
    ),
    "per_one_side": (
        "Применена только одна граница периода «{base}» ({have}), второй границы нет",
        "Only one boundary of period \"{base}\" is applied ({have}); the other is missing",
    ),
    "word_start": ("начало", "start"),
    "word_end": ("конец", "end"),
    "per_twice": (
        "Период «{base}» применён сразу к нескольким датам таблицы {table}: {cols}; останутся только строки, где подходят все",
        "Period \"{base}\" is applied to several dates of table {table} at once: {cols}; only rows matching all of them remain",
    ),
    "per_mismatch": (
        "{label} считается по таблице {table} без отбора по датам, а в другом месте запроса период есть: итоги нельзя сравнивать",
        "{label} is computed from table {table} without any date filter while the period is applied elsewhere in the query: the totals are not comparable",
    ),
    "per_nodate": (
        "Неизвестно, есть ли в таблице {table} дата: {label} считается без периода",
        "It is not known whether table {table} has a date: {label} is computed without the period",
    ),
    "per_problems": ("{list:semi}.", "{list:semi}."),
    "per_unsure": ("Не удалось определить, применён ли период: {list:semi}. Если нет, число посчитано за другой срок.", "Could not determine whether the period is applied: {list:semi}. If it is not, the number covers a different time span."),
    "fix_period": (
        "Примените период один раз и везде: по одной дате таблицы, >= {start} и < {end}",
        "Apply the period once and everywhere: one date per table, >= {start} and < {end}",
    ),
    "fix_period_simple": (
        "Запишите период простыми условиями: колонка >= {start} AND колонка < {end}",
        "Write the period as plain conditions: column >= {start} AND column < {end}",
    ),
})

# --- какая дата взята (Ч-07) ------------------------------------------------------------------------------
add({
    "chk_date_other": (
        "Запрос отбирает или разбивает по дате {table}.{column}, а главная дата таблицы — {main}. Число будет про другое событие.",
        "The query filters or splits by the date {table}.{column}, but the main date of the table is {main}. The number will be about a different event.",
    ),
    "fix_chk_date_other": (
        "Возьмите {main} вместо {column} или подтвердите, что нужна именно {column}",
        "Use {main} instead of {column}, or confirm that {column} is really the one you need",
    ),
    "date_unnamed": (
        "Взята дата {table}.{column}, которой нет среди описанных в знаниях; главная дата таблицы — {main}.",
        "The date {table}.{column} is used, but it is not among the dates described in knowledge; the main date of the table is {main}.",
    ),
    "fix_date_unnamed": (
        "Возьмите {main} вместо {column} или подтвердите выбор даты",
        "Use {main} instead of {column}, or confirm the choice of date",
    ),
    "date_assumed": (
        "Главная дата в {table} — {column}, но это только предположение программы: в таблице есть и другие даты ({others}), а вы выбор не подтверждали.",
        "The main date in {table} is {column}, but that is only the program's assumption: the table has other dates ({others}) and you have not confirmed the choice.",
    ),
    "fix_date_assumed": (
        "Попросите человека подтвердить, что период считается по {column}",
        "Ask a person to confirm that the period is counted by {column}",
    ),
    "date_unk_named": (
        "В знаниях о {table} названы даты ({named}), но главная не выбрана; запрос считает по {column}.",
        "The knowledge about {table} names dates ({named}), but the main one is not chosen; the query counts by {column}.",
    ),
    "date_unk_table": ("таблица {table} не описана в знаниях", "table {table} is not described in knowledge"),
    "date_unk_siblings": (
        "в знаниях нет главной даты таблицы {table}, а в ней несколько дат ({dates})",
        "knowledge has no main date for table {table}, which has several dates ({dates})",
    ),
    "date_unk_unrec": (
        "дата {table}.{column} стоит в условии, которое проверка не разбирает (OR, NOT, CASE, функция)",
        "the date {table}.{column} is used in a condition the check cannot analyse (OR, NOT, CASE, a function)",
    ),
    "date_unsure": (
        "Не удалось определить, главная ли это дата: {list:semi}. {hint}",
        "Could not determine whether this is the main date: {list:semi}. {hint}",
    ),
    "fix_date_study": ("Изучите таблицу и подтвердите главную дату", "Study the table and confirm the main date"),
})

# --- единицы и валюты (Ч-08) ------------------------------------------------------------------------------
add({
    "unbound_col": ("колонка {col} не привязана к таблице", "column {col} is not linked to a table"),
    "unk_table_col": ("{label}, колонка {column}", "{label}, column {column}"),
    "agg_why": ("{why}", "{why}"),
    "ur_filter_unparsed": (
        "условие FILTER с валютой слишком сложное для проверки",
        "the FILTER condition on the currency is too complex for the check",
    ),
    "ur_filter_names": (
        "FILTER называет валюту, но не выбирает одну",
        "FILTER mentions the currency but does not pick a single one",
    ),
    "ur_case_unparsed": (
        "условие CASE с валютой слишком сложное для проверки",
        "the CASE condition on the currency is too complex for the check",
    ),
    "ur_case_unguarded": (
        "в CASE есть ветка, которая берёт сумму без отбора по валюте",
        "a CASE branch takes the amount without selecting a currency",
    ),
    "ur_case_mixed": (
        "в CASE складываются разные валюты без перевода",
        "CASE adds different currencies without converting them",
    ),
    "ur_inside": (
        "валюта стоит внутри суммы в форме, которую проверка не разбирает",
        "the currency is inside the sum in a form the check cannot analyse",
    ),
    "ur_having": ("валюта упомянута в HAVING", "the currency is mentioned in HAVING"),
    "ur_or_many": ("OR оставляет несколько валют", "OR leaves several currencies in"),
    "ur_cond_complex": (
        "валюта стоит в условии с OR, NOT, CASE или функцией",
        "the currency is used in a condition with OR, NOT, CASE or a function",
    ),
    "unit_mix_add": (
        "В выражении {expr} складываются величины в разных единицах ({a} и {b}) без перевода: результат будет неверен в разы.",
        "The expression {expr} adds values in different units ({a} and {b}) without converting them: the result will be off by a large factor.",
    ),
    "unit_mix_div": (
        "В выражении {expr} делятся величины в разных единицах ({a} и {b}) без перевода: результат будет неверен в разы.",
        "The expression {expr} divides values in different units ({a} and {b}) without converting them: the result will be off by a large factor.",
    ),
    "unit_mix_cmp": (
        "В выражении {expr} сравниваются величины в разных единицах ({a} и {b}) без перевода: сравнение будет неверным.",
        "The expression {expr} compares values in different units ({a} and {b}) without converting them: the comparison will be wrong.",
    ),
    "fix_unit_mix": (
        "Приведите величины к одной единице: умножьте или разделите на коэффициент перевода (например, минуты / 60 = часы)",
        "Convert the values to one unit: multiply or divide by a conversion factor (for example minutes / 60 = hours)",
    ),
    "how_knowledge": ("по знаниям", "from knowledge"),
    "how_name": ("по имени колонки, знаний о единицах нет", "from the column name, there is no knowledge about units"),
    "unit_bad": (
        "Суммы {column} в {table} могут быть в разных валютах или единицах: единица хранится в колонке {ucol} ({how}), а запрос по ней не отбирает и не группирует. Если единиц несколько, они сложены в одно число. Данными это не проверено.",
        "The amounts {column} in {table} may be in different currencies or units: the unit is stored in the column {ucol} ({how}), but the query neither filters nor groups by it. If there are several units they are added into one number. The data does not confirm it.",
    ),
    "unit_bad_why": (
        "Суммы {column} в {table} могут быть в разных валютах или единицах: единица хранится в колонке {ucol} ({how}), а запрос по ней не отбирает и не группирует ({why}). Если единиц несколько, они сложены в одно число. Данными это не проверено.",
        "The amounts {column} in {table} may be in different currencies or units: the unit is stored in the column {ucol} ({how}), but the query neither filters nor groups by it ({why}). If there are several units they are added into one number. The data does not confirm it.",
    ),
    "fix_unit_bad": (
        "Добавьте отбор {ucol} = '<одна валюта>' или группировку по {ucol}",
        "Add a filter {ucol} = '<one currency>' or group by {ucol}",
    ),
    "unit_unsure": (
        "Не удалось определить, смешаны ли единицы или валюты: {list:semi}. Если смешаны, суммы сложены в одно неверное число. {hint}",
        "Could not determine whether units or currencies are mixed: {list:semi}. If they are, the sums are added into one wrong number. {hint}",
    ),
    "fix_unit_study": (
        "Изучите таблицу и отметьте колонку единицы или валюты, либо запишите отбор валюты простым условием",
        "Study the table and mark the unit or currency column, or write the currency filter as a plain condition",
    ),
})

# --- остатки и несуммируемые величины (Ч-09) --------------------------------------------------------------
add({
    "na_sum": (
        "{label}, колонка {column} — величина, которую нельзя суммировать ({why}): сумма по строкам ничего не значит.",
        "{label}, column {column} is a value that cannot be summed ({why}): a sum over rows means nothing.",
    ),
    "fix_na": (
        "Возьмите AVG, MIN или MAX либо умножьте на количество (цена × количество)",
        "Use AVG, MIN or MAX, or multiply by a quantity (price × quantity)",
    ),
    "bal_how_knowledge": ("в знаниях помечена как остаток", "is marked in knowledge as a balance"),
    "bal_how_name": ("по названию похожа на остаток", "looks like a balance by its name"),
    "bal_dates_unknown": ("дата среза неизвестна", "the snapshot date is unknown"),
    "bal_sum": (
        "{table}.{column} {how}, а запрос складывает её по нескольким датам среза ({dates}): "
        "ни одна дата не выбрана отбором и не стоит в группировке.",
        "{table}.{column} {how}, but the query adds it up across several snapshot dates ({dates}): "
        "no date is fixed by a filter or used in the grouping.",
    ),
    "fix_bal": (
        "Выберите одну дату среза ({dates}) отбором или добавьте её в группировку как есть",
        "Fix one snapshot date ({dates}) with a filter, or add it to the grouping as is",
    ),
    "bal_unk_date": (
        "{table}.{column}: дата среза стоит в условии, которое проверка не разбирает",
        "{table}.{column}: the snapshot date is used in a condition the check cannot analyse",
    ),
    "bal_unsure": (
        "Не удалось определить, складываются ли остатки за разные даты: {list:semi}. Если складываются, число завышено. {hint}",
        "Could not determine whether balances for different dates are added up: {list:semi}. If they are, the number is overstated. {hint}",
    ),
    "fix_bal_study": (
        "Изучите таблицу и отметьте остатки, либо запишите дату среза простым условием",
        "Study the table and mark the balance columns, or write the snapshot date as a plain condition",
    ),
})

# --- обрезанный список (Ч-12) -----------------------------------------------------------------------------
add({
    "trunc_result": (
        "Результат обрезан пределом строк ({rows:строка|строки|строк}): итог или вывод по нему был бы по неполному списку.",
        "The result was cut off by the row limit ({rows:row|rows}): a total or conclusion based on it would rest on an incomplete list.",
    ),
    "fix_trunc": (
        "Сузьте запрос (период, отбор) или сведите данные в самом запросе, чтобы результат уместился в предел",
        "Narrow the query (period, filter) or aggregate inside the query so the result fits within the limit",
    ),
    "lim_nested": (
        "{text} без ORDER BY во вложенном условии: отбираются произвольные строки",
        "{text} without ORDER BY in a nested condition: arbitrary rows are picked",
    ),
    "lim_top": (
        "{text} без ORDER BY: вернутся произвольные строки, а не первые по порядку",
        "{text} without ORDER BY: arbitrary rows are returned, not the first ones in order",
    ),
    "lim_sub": (
        "{text} без ORDER BY внутри подзапроса: дальше работают с произвольной частью строк",
        "{text} without ORDER BY inside a subquery: the rest of the query works on an arbitrary part of the rows",
    ),
    "lim_total": (
        "{text} внутри подзапроса, а поверх него считается итог: итог по части списка",
        "{text} inside a subquery with a total calculated over it: the total covers only part of the list",
    ),
    "rn_label": ("отбор по номеру строки ({col} {op} …)", "a filter on the row number ({col} {op} …)"),
    "rn_noorder": (
        "{label} без ORDER BY в окне: берутся произвольные строки",
        "{label} without ORDER BY in the window: arbitrary rows are picked",
    ),
    "rn_total": (
        "{label} в подзапросе, а поверх него считается итог: итог по части списка",
        "{label} in a subquery with a total calculated over it: the total covers only part of the list",
    ),
    "rn_unrec": (
        "номер строки из окна стоит в условии, которое проверка не разбирает",
        "the window row number is used in a condition the check cannot analyse",
    ),
    "trunc_list": (
        "Список обрезан: {list:semi}. Это нельзя называть итогом.",
        "The list is truncated: {list:semi}. It cannot be presented as a total.",
    ),
    "fix_trunc_list": (
        "Уберите LIMIT или отбор по номеру строки из подзапроса, по которому считается итог, либо добавьте ORDER BY, если нужен рейтинг",
        "Remove the LIMIT or the row-number filter from the subquery the total is computed over, or add ORDER BY if a ranking is wanted",
    ),
    "trunc_unsure": (
        "Не удалось определить, обрезан ли список: {list:semi}. Если обрезан, итог посчитан по части данных.",
        "Could not determine whether the list is truncated: {list:semi}. If it is, the total covers only part of the data.",
    ),
    "fix_trunc_unsure": (
        "Запишите отбор по номеру строки простым условием: rn <= N",
        "Write the row-number filter as a plain condition: rn <= N",
    ),
})

# --- периоды действия, версии, длина периода (Ч-14) ------------------------------------------------------------
add({
    "how_col_name": ("по названию колонки, знаний нет", "from the column name, there is no knowledge"),
    "ph_date": ("<дата>", "<date>"),
    "ph_entity": ("<сущность>", "<entity>"),
    "ph_window_end": ("конец окна", "window end"),
    "ph_window_start": ("начало окна", "window start"),
    "ver_pinned": (
        "Таблица {table} ({how}): версия ({cols}) закреплена константой {values}. У всех сущностей берётся одна и та же версия, "
        "а не последняя: если нужна «первая попытка» или аудит версий, так и задумано, иначе часть сущностей учтена не по актуальной версии.",
        "Table {table} ({how}): the version ({cols}) is pinned to the constant {values}. The same version is taken for every entity, "
        "not the latest one: that is fine for a \"first attempt\" or a version audit, otherwise some entities are counted by a stale version.",
    ),
    "fix_ver_pinned": (
        "Если нужна последняя версия, выберите её явно: максимум версии по сущности, окно или DISTINCT ON",
        "If you need the latest version, select it explicitly: the maximum version per entity, a window function or DISTINCT ON",
    ),
    "ver_validity": (
        "Таблица {table} ({how}): у сущности несколько строк, а период действия ({cols}) в запросе не ограничен. {tail}",
        "Table {table} ({how}): an entity has several rows, and the validity period ({cols}) is not restricted in the query. {tail}",
    ),
    "ver_version": (
        "Таблица {table} ({how}): у сущности несколько строк, а версия ({cols}) в запросе не ограничена. {tail}",
        "Table {table} ({how}): an entity has several rows, and the version ({cols}) is not restricted in the query. {tail}",
    ),
    "tail_validity_distinct": (
        "Считаются различные сущности по всей истории периодов: попадают и те, чей период давно закончился или ещё не начался. "
        "Если нужно «сейчас» или состояние на дату, период не ограничен.",
        "Distinct entities are counted over the whole period history, including those whose period ended long ago or has not begun. "
        "If \"now\" or the state on a date is needed, the period is not restricted.",
    ),
    "tail_validity_count": (
        "Записи считаются по каждой строке периода, а у сущности их несколько: число — записей, а не сущностей.",
        "Records are counted for every period row and an entity has several: the number counts records, not entities.",
    ),
    "tail_validity_values": (
        "Значения берутся из каждой строки периода, а у сущности их несколько: значения повторяются или берутся устаревшие.",
        "Values are taken from every period row and an entity has several: values are repeated or stale ones are used.",
    ),
    "tail_version_count": (
        "Записи считаются по всем версиям сущности: число — записей, а не сущностей.",
        "Records are counted across all versions of an entity: the number counts records, not entities.",
    ),
    "tail_version_values": (
        "Значения берутся из всех версий сущности: одна сущность учтена несколько раз, часть версий устарела.",
        "Values are taken from all versions of an entity: one entity is counted several times and some versions are stale.",
    ),
    "fix_ver_validity": (
        "Добавьте условие на дату внутри периода ({a} <= {date} и {date} < {b}, либо {b} IS NULL для действующих)",
        "Add a date condition inside the period ({a} <= {date} and {date} < {b}, or {b} IS NULL for current rows)",
    ),
    "fix_ver_version": (
        "Оставьте одну версию на сущность: row_number() OVER (PARTITION BY {entity} ORDER BY {ver} DESC) и rn = 1",
        "Keep one version per entity: row_number() OVER (PARTITION BY {entity} ORDER BY {ver} DESC) and rn = 1",
    ),
    "ver_current": (
        "В таблице {table} есть признак действующей записи ({cols}), а запрос его не использует: старые строки сущности попадают в итог.",
        "Table {table} has a current-record flag ({cols}) that the query does not use: old rows of an entity end up in the result.",
    ),
    "fix_ver_current": ("Добавьте отбор {col} = true", "Add the filter {col} = true"),
    "ver_deleted": (
        "В таблице {table} есть флаг удаления ({cols}), а запрос его не учитывает: удалённые записи попадают в итог.",
        "Table {table} has a deletion flag ({cols}) that the query ignores: deleted records end up in the result.",
    ),
    "fix_ver_deleted": ("Добавьте отбор {col} = false", "Add the filter {col} = false"),
    "ver_end_unknown": (
        "Таблица {table}: неизвестно, входит ли конец периода ({end}) в сам период, а запрос сравнивает дату с концом строго (<). "
        "Если конец входит, последний день каждого периода теряется.",
        "Table {table}: it is not known whether the period end ({end}) belongs to the period, and the query compares the date with the end strictly (<). "
        "If the end belongs to the period, the last day of every period is lost.",
    ),
    "fix_ver_end_unknown": (
        "Уточните у владельца данных, входит ли {end} в период; если да, замените «< {end}» на «<= {end}»",
        "Ask the data owner whether {end} belongs to the period; if it does, replace \"< {end}\" with \"<= {end}\"",
    ),
    "ver_end_lost": (
        "Таблица {table}: конец периода входит в период (следующий начинается на день позже), а запрос сравнивает дату с концом строго (<): "
        "последний день каждого периода не попадает ни в один период, строки этого дня теряются.",
        "Table {table}: the period end belongs to the period (the next one starts a day later), but the query compares the date with the end strictly (<): "
        "the last day of every period falls into no period and its rows are lost.",
    ),
    "fix_ver_end_lost": (
        "Замените «< {end}» на «<= {end}» (или используйте BETWEEN)",
        "Replace \"< {end}\" with \"<= {end}\" (or use BETWEEN)",
    ),
    "ver_unsure": (
        "Не удалось определить, есть ли у этих таблиц несколько строк на одну сущность (периоды, версии): {names}. Если есть, записи посчитаны несколько раз. {hint}",
        "Could not determine whether these tables have several rows per entity (periods, versions): {names}. If they do, records are counted several times. {hint}",
    ),
    "fix_ver_study": (
        "Изучите таблицы: нужны знания о периодах действия и версиях строк",
        "Study the tables: knowledge about validity periods and row versions is needed",
    ),
    "pl_plus1": (
        "Длина периода в {label} считается с «+ 1», а конец в период не входит (следующий период начинается в день конца): "
        "на каждый период набегает лишний день.",
        "The period length in {label} is computed with \"+ 1\" although the end is not part of the period (the next period starts on the end day): "
        "every period gets one extra day.",
    ),
    "fix_pl_plus1": ("Уберите «+ 1»: длина периода — {end} − {start}", "Remove \"+ 1\": the period length is {end} − {start}"),
    "pl_noplus": (
        "Длина периода в {label} считается разностью краёв ({end} − {start}), а конец входит в период: "
        "последний день каждого периода не учтён, итог меньше на число периодов.",
        "The period length in {label} is the difference between the edges ({end} − {start}) although the end is part of the period: "
        "the last day of each period is missed and the total is short by the number of periods.",
    ),
    "fix_pl_noplus": (
        "Добавьте «+ 1» к разности ({end} − {start} + 1)",
        "Add \"+ 1\" to the difference ({end} − {start} + 1)",
    ),
    "pl_unknown": (
        "Длина периода в {label} считается разностью краёв ({end} − {start}); неизвестно, входит ли конец в период. "
        "Если входит, последний день не учтён.",
        "The period length in {label} is the difference between the edges ({end} − {start}); it is not known whether the end belongs to the period. "
        "If it does, the last day is missed.",
    ),
    "fix_pl_unknown": (
        "Уточните у владельца данных, входит ли {end} в период",
        "Ask the data owner whether {end} belongs to the period",
    ),
    "pl_window": (
        "Период в {label} отобран по окну запроса, а длина берётся целиком: часть периода вне окна попадает в итог.",
        "The period in {label} is selected by the query window but its length is taken whole: the part of the period outside the window is included in the result.",
    ),
    "fix_pl_window": (
        "Обрежьте края по окну: LEAST({end}, {wend}) − GREATEST({start}, {wstart})",
        "Clip the edges to the window: LEAST({end}, {wend}) − GREATEST({start}, {wstart})",
    ),
    "clk_zone_unknown": (
        "Граница времени «{text}» задана со смещением {offset}; пояс проекта проверке не известен, поэтому нельзя сказать, совпадает ли он со смещением границы.",
        "The time boundary \"{text}\" has offset {offset}; the project time zone is not known to the check, so it cannot tell whether it matches the offset.",
    ),
    "clk_zone_unknown_named": (
        "Граница времени «{text}» задана со смещением {offset}; пояс проекта ({zone}) проверке не известен, поэтому нельзя сказать, совпадает ли он со смещением границы.",
        "The time boundary \"{text}\" has offset {offset}; the project time zone ({zone}) is not known to the check, so it cannot tell whether it matches the offset.",
    ),
    "fix_clk_zone": ("Укажите часовой пояс проекта в настройках источника", "Set the project time zone in the source settings"),
    "clk_mismatch": (
        "Граница времени «{text}» задана со смещением {offset}, а пояс проекта ({zone}) на эту дату {want}: сутки или месяц отсчитываются "
        "по другому поясу, события у границы попадут в соседний период.",
        "The time boundary \"{text}\" has offset {offset}, but the project time zone ({zone}) is {want} on that date: days or months are cut by a different zone "
        "and events near the boundary fall into the neighbouring period.",
    ),
    "fix_clk_mismatch": (
        "Если вопрос местный, укажите смещение {want} или пояс явно (AT TIME ZONE '{zone}')",
        "If the question is local, use the offset {want} or state the zone explicitly (AT TIME ZONE '{zone}')",
    ),
})

# --- среднее от средних, ловушки времени (Ч-10, Ч-15) -----------------------------------------------------------
add({
    "avg_avg": (
        "Среднее считается от средних по группам. Группы разного размера весят одинаково, поэтому результат не равен среднему по всем записям.",
        "An average of per-group averages. Groups of different sizes weigh the same, so the result is not the average over all records.",
    ),
    "fix_avg_avg": (
        "Считайте среднее по исходным строкам или взвешивайте: SUM(сумма) / SUM(число записей)",
        "Average over the original rows or weight the groups: SUM(amount) / SUM(record count)",
    ),
    "avg_ratio": (
        "Среднее считается от долей (отношений), посчитанных по группам. Знаменатели групп разные, и среднее долей не равно общей доле.",
        "An average of per-group ratios. The groups have different denominators, so the average of ratios is not the overall ratio.",
    ),
    "fix_avg_ratio": (
        "Возьмите общую долю: SUM(числитель) / SUM(знаменатель) по всем группам",
        "Use the overall ratio: SUM(numerator) / SUM(denominator) over all groups",
    ),
    "avg_minmax": (
        "Складываются минимумы или максимумы по группам. Сумма самых малых (или самых больших) значений каждой группы редко что-то значит.",
        "Per-group minimums or maximums are added up. The sum of each group's smallest (or largest) value rarely means anything.",
    ),
    "fix_avg_minmax": (
        "Если нужна сумма, складывайте исходные значения; если нужен размах, берите MIN и MAX по всем записям сразу",
        "If you need a total, add up the original values; if you need a range, take MIN and MAX over all records at once",
    ),
    "avg_row_ratio": (
        "Среднее от отношения двух колонок по строкам. У строк разный знаменатель, и среднее таких отношений не равно отношению сумм. "
        "Если именно «процент по строке» и нужен (средняя скидка), так и задумано.",
        "An average of the ratio of two columns row by row. Rows have different denominators, so the average of such ratios is not the ratio of sums. "
        "If a per-row percentage is what you want (an average discount), that is fine.",
    ),
    "fix_avg_row_ratio": (
        "Для общей доли возьмите SUM(числитель) / SUM(знаменатель); для среднего по строкам назовите показатель в знаниях",
        "For an overall ratio use SUM(numerator) / SUM(denominator); for a per-row average, name the measure in knowledge",
    ),
    "avg_count_distinct": (
        "Складываются числа уникальных значений по группам. Одно значение, попавшее в несколько групп, посчитано несколько раз.",
        "Per-group counts of distinct values are added up. A value that appears in several groups is counted several times.",
    ),
    "fix_avg_count_distinct": (
        "Считайте COUNT(DISTINCT …) одним запросом по всем записям без промежуточной группировки",
        "Count COUNT(DISTINCT …) in one pass over all records, without an intermediate grouping",
    ),
    "tz_bare": (
        "Колонка {table}.{column} хранится со временем и часовым поясом (UTC), а {expr} считает сутки или час без явного пояса: "
        "события около полуночи попадут не в те сутки, а граница зависит от пояса сеанса. Укажите пояс: (колонка AT TIME ZONE '<пояс>').",
        "Column {table}.{column} stores a time with a time zone (UTC), but {expr} cuts days or hours without an explicit zone: "
        "events near midnight land in the wrong day, and the boundary depends on the session time zone. State the zone: (column AT TIME ZONE '<zone>').",
    ),
    "midnight_hours": (
        "Условие по часу от {lo} до {hi}: начало позже конца, интервал переходит через полночь, а записан одним диапазоном (AND или BETWEEN): "
        "ни одна строка не подойдёт.",
        "The hour condition from {lo} to {hi} starts after it ends: the interval crosses midnight but is written as one range (AND or BETWEEN), so no row can match.",
    ),
    "midnight_time": (
        "Условие по времени от {lo} до {hi}: начало позже конца, интервал переходит через полночь, а записан одним диапазоном: ни одна строка не подойдёт.",
        "The time condition from {lo} to {hi} starts after it ends: the interval crosses midnight but is written as one range, so no row can match.",
    ),
    "fix_midnight": (
        "Запишите интервал через полночь двумя частями: час >= начала OR час < конца; сутки считайте с явным поясом",
        "Write an interval across midnight in two parts: hour >= start OR hour < end; cut days with an explicit time zone",
    ),
    "ts_vs_date_end": (
        "Конец периода {table} — дата, и он входит в период, а сравнивается время: показания после полуночи последнего дня отбрасываются. "
        "Приведите время к дате (колонка::date) или сравнивайте с концом + 1 день строго.",
        "The end of period {table} is a date and belongs to the period, but a timestamp is compared with it: readings after midnight of the last day are dropped. "
        "Cast the timestamp to a date (column::date) or compare strictly with the end + 1 day.",
    ),
})

# --- проверки по данным (запросы-доказательства) -----------------------------------------------------------
add({
    "pr_no_probe": ("доступа к данным нет", "there is no access to the data"),
    "pr_budget": ("вышел общий предел времени проверок", "the overall time limit for the checks ran out"),
    "pr_timeout": ("вышел предел времени", "the time limit ran out"),
    "pr_failed": ("запрос проверки не выполнен ({code})", "the check query failed ({code})"),
    "pr_conn": ("соединение оборвалось", "the connection was lost"),
    "pr_norows": ("запрос проверки не вернул строк", "the check query returned no rows"),
    "pr_cap": (
        "часть кандидатов не проверялась: достигнут предел числа запросов",
        "some candidates were not checked: the query count limit was reached",
    ),
    "pr_nokey": (
        "для таблицы нет ключа в знаниях или запрос нельзя разобрать на части",
        "the table has no key in knowledge, or the query cannot be split into parts",
    ),
    "pr_empty": ("по условиям запроса строк нет, сравнивать нечего", "the query conditions select no rows, there is nothing to compare"),
    "pr_unit_hidden": ("колонка единицы не видна из места суммы", "the unit column is not visible from where the sum is computed"),
    "proof_note": (
        "{text} По данным доказать не удалось: {list:semi}.",
        "{text} It could not be proven from the data: {list:semi}.",
    ),
    "fan_proven": (
        "Доказано запросом к данным: {agg} даёт {after} при соединении, а без размножения строк было бы {before}.",
        "Proven by a query to the data: {agg} gives {after} with the join, while without row multiplication it would be {before}.",
    ),
    "fan_proven_ratio": (
        "Доказано запросом к данным: {agg} даёт {after} при соединении, а без размножения строк было бы {before} (итог завышен примерно в {k:num}×).",
        "Proven by a query to the data: {agg} gives {after} with the join, while without row multiplication it would be {before} (the total is overstated about {k:num}×).",
    ),
    "unit_proven": (
        "Доказано запросом к данным: в {agg} сложены разные значения {ucol} (в одной группе их до {n}).",
        "Proven by a query to the data: {agg} adds different values of {ucol} (up to {n} in one group).",
    ),
    "part_proven": (
        "{text} Данные подтвердили, что соединение размножает строки: число неверно.",
        "{text} The data confirmed that the join multiplies rows: the number is wrong.",
    ),
})

# --- ShapeClassifier: причины отказа (для журнала и человека; модели уходит только короткий общий текст) -----
add({
    "rj_func_type": ('функция {node} не из разрешённых', 'function {node} is not on the allowed list'),
    "rj_func": ('функция {node} не из разрешённых', 'function {node} is not on the allowed list'),
    "rj_nokey": ('нет проверенных знаний о ключе таблицы {table}: размер группы не посчитать', 'there is no verified knowledge about the key of table {table}, so the group size cannot be counted'),
    "rj_unbound": ('колонка {col} не привязана к таблице', 'column {col} is not linked to a table'),
    "rj_agg": ('агрегат {node} не из разрешённых', 'aggregate {node} is not on the allowed list'),
    "rj_window": ('оконная функция или WITHIN GROUP', 'a window function or WITHIN GROUP'),
    "rj_func_group": ('функция {node} в разрезе не из разрешённых', 'function {node} in the grouping is not on the allowed list'),
    "rj_cond_in_agg": ('условие {node} внутри агрегата не разрешено', 'condition {node} inside an aggregate is not allowed'),
    "rj_table_undef": ('таблица {alias} не определена', 'table {alias} is not defined'),
    "rj_col_loose": ('колонка {node} не из группировки и не под агрегатом', 'column {node} is neither in the grouping nor under an aggregate'),
    "rj_source": ('источник {alias} — подзапрос или не таблица', 'source {alias} is a subquery or not a table'),
    "rj_node_cond": ('{node} в условии агрегата не разрешено', '{node} in an aggregate condition is not allowed'),
    "rj_node_group": ('{node} в разрезе не разрешено', '{node} in the grouping is not allowed'),
    "rj_node_out": ('{node} в выводе не разрешено', '{node} in the output is not allowed'),
    "rj_node_arg": ('{node} в аргументе агрегата не разрешено', '{node} in an aggregate argument is not allowed'),
    "rj_not_measure": ('{table}.{column} — не мера (ключ, идентификатор или не число)', '{table}.{column} is not a measure (a key, an identifier or not a number)'),
    "rj_intdiv": ('целочисленное деление', 'integer division'),
    "rj_sub_table": ('таблица подзапроса не определена', 'the subquery table is not defined'),
    "rj_structure": ('структура запроса не разобрана', 'the query structure could not be analysed'),
    "rj_cast": ('приведение не к числовому типу с дробной частью', 'a cast to a type that is not numeric with a fractional part'),
    "rj_sub_notables": ('подзапрос с мерой читает не из таблиц', 'a subquery with a measure does not read from tables'),
    "rj_sub_notsimple": ('подзапрос с мерой стоит не в простом условии (под NOT или OR)', 'a subquery with a measure is not in a simple condition (under NOT or OR)'),
    "rj_sub_nested": ('подзапрос внутри подзапроса в отборе', 'a subquery inside a subquery in a filter'),
    "rj_sub_in_agg": ('подзапрос в условии агрегата', 'a subquery in an aggregate condition'),
    "rj_sub_group": ('подзапрос в разрезе', 'a subquery in the grouping'),
    "rj_sub_shape": ('подзапрос в отборе непонятной формы', 'a subquery in a filter of an unrecognised form'),
    "rj_sub_out": ('подзапрос в выводе должен быть одним итогом без группировки', 'a subquery in the output must be a single total without grouping'),
    "rj_sub_in": ('подзапрос в IN', 'a subquery in IN'),
    "rj_nofrom": ('нет источников в FROM', 'there are no sources in FROM'),
    "rj_sub_unbound": ('колонка подзапроса не привязана к таблице', 'a subquery column is not linked to a table'),
    "rj_group_unbound": ('колонка группировки не привязана к таблице', 'a grouping column is not linked to a table'),
    "rj_star": ('звёздочка (*) в аргументе агрегата', 'a star (*) in an aggregate argument'),
    "rj_star_out": ('звёздочка (*) в выводе', 'a star (*) in the output'),
    "rj_div": ('деление допускается только на ненулевое число, записанное в запросе', 'division is allowed only by a non-zero number written in the query'),
    "rj_group": ('группировка не разобрана', 'the grouping could not be analysed'),
    "rj_sub_deep": ('вложенный подзапрос в выводе', 'a nested subquery in the output'),
    "rj_noagg": ('в выводе нет агрегатов: это список значений', 'there are no aggregates in the output: it is a list of values'),
    "rj_many_cols": ('в аргументе агрегата слишком много колонок', 'too many columns in an aggregate argument'),
    "rj_with": ('WITH или SELECT DISTINCT', 'WITH or SELECT DISTINCT'),
    "rj_sample": ('TABLESAMPLE', 'TABLESAMPLE'),
    "rj_sum_distinct": ('SUM или AVG с DISTINCT', 'SUM or AVG with DISTINCT'),
    "rj_minmax_col": ('MIN или MAX не над колонкой', 'MIN or MAX not over a column'),
    "rj_minmax_date": ('MIN или MAX над колонкой не типа «дата»', 'MIN or MAX over a column that is not a date'),
    "rj_in_notkey": ('IN (SELECT …) не по ключу', 'IN (SELECT …) not on a key'),
    "rj_in_onecol": ('IN (SELECT …) допускается только по одной колонке-ключу', 'IN (SELECT …) is allowed only on a single key column'),
    "rj_filter": ('FILTER не у суммы, счёта или среднего', 'FILTER not on a sum, count or average'),
    "rj_exists": ('EXISTS без настоящей связи колонки внешней таблицы с колонкой внутренней', 'EXISTS without a real link between an outer-table column and an inner one'),
    "rj_count_distinct": ('COUNT(DISTINCT …) допускается только по одной колонке', 'COUNT(DISTINCT …) is allowed only on a single column'),
    "rj_count_expr": ('COUNT над выражением', 'COUNT over an expression'),
    "rj_coalesce": ('COALESCE допускается только с числом, записанным в запросе', 'COALESCE is allowed only with a number written in the query'),
})

add({
    "shape_model_form": (
        "Результат нельзя показать как итоги: запрос не укладывается в форму, для которой это можно доказать.",
        "The result cannot be shown as totals: the query does not fit a form for which this can be proven.",
    ),
    "shape_model_size": (
        "Результат нельзя показать как итоги: не доказано, что в каждой группе достаточно записей.",
        "The result cannot be shown as totals: it is not proven that every group has enough records.",
    ),
    "shape_model_check": (
        "Результат нельзя показать как итоги: проверку размеров групп выполнить не удалось.",
        "The result cannot be shown as totals: the group size check could not be run.",
    ),
    "shape_model_parse": (
        "Результат нельзя показать как итоги: запрос не разобран.",
        "The result cannot be shown as totals: the query could not be parsed.",
    ),
    "shape_tagged": ("[{tag}] {text}", "[{tag}] {text}"),
    "sh_union": ("составной запрос (UNION и подобное)", "a compound query (UNION and the like)"),
    "sh_unparsed": (
        "конструкция, которую проверки не разбирают: {list}",
        "a construct the checks cannot analyse: {list}",
    ),
    "sh_dict_size": ("размер справочника не посчитан: {reason}", "the size of the lookup table was not counted: {reason}"),
    "sh_groups_size": ("размер групп не посчитан: {reason}", "the group sizes were not counted: {reason}"),
    "sh_nogroup": ("запрос не вернул ни одной группы", "the query returned no groups"),
    "sh_small": (
        "есть группа или условие меньше чем из {n:записи|записей|записей}",
        "there is a group or condition with fewer than {n:record|records}",
    ),
    "sh_ok": ("все условия доказаны", "all conditions are proven"),
})

# --- паспорт числа ----------------------------------------------------------------------------------------
add({
    "pass_unparsed": (
        "Запрос не разобран ({reason}): отборы, период и таблицы не определены",
        "The query could not be parsed ({reason}): filters, period and tables are not determined",
    ),
    "pass_partial": (
        "Отборы в паспорте показаны не полностью: {list:semi}. Полные условия — в тексте запроса.",
        "The filters in the passport are incomplete: {list:semi}. The full conditions are in the query text.",
    ),
    "pass_period_col": ("Период — по колонке {col}", "The period is applied to column {col}"),
    "flt_join": ("в соединении: {sql}", "in the join: {sql}"),
    "flt_having": ("после группировки: {sql}", "after grouping: {sql}"),
    "flt_agg": ("внутри агрегата: {sql}", "inside the aggregate: {sql}"),
    "unsh_limit": ("результат обрезан (LIMIT, OFFSET или FETCH)", "the result is cut (LIMIT, OFFSET or FETCH)"),
    "unsh_distinct_on": ("DISTINCT ON оставляет по одной строке на ключ", "DISTINCT ON keeps one row per key"),
    "unsh_sample": ("берётся выборка части строк", "only a sample of the rows is taken"),
    "unsh_case": ("условия CASE внутри агрегатов", "CASE conditions inside aggregates"),
})

# --- что посчитано в колонке (фраза паспорта) -----------------------------------------------------------------
add({
    "rd_rows_of_table": ("количество строк таблицы {table}", "the number of rows in table {table}"),
    "rd_rows_of_step": ("количество строк: {step}", "the number of rows: {step}"),
    "rd_rows_of_tables": (
        "количество строк после соединения таблиц {tables}: это строки соединения, а не люди и не объекты",
        "the number of rows after joining tables {tables}: these are join rows, not people or objects",
    ),
    "rd_rows_of_subquery": ("количество строк промежуточного результата", "the number of rows in an intermediate result"),
    "rd_q": ("«{name}»", "\"{name}\""),
    "rd_subquery": ("подзапрос", "subquery"),
    "rd_date_unnamed": ("дата не названа", "no date named"),
    "rd_per_group": ("{inner}, отдельно по {groups}", "{inner}, separately by {groups}"),
    "rd_count_values": ("количество непустых значений колонки {column}", "the number of non-empty values of column {column}"),
    "rd_count_distinct": ("количество разных значений колонки {column}", "the number of distinct values of column {column}"),
    "rd_sum": ("сумма по колонке {column}", "the sum of column {column}"),
    "rd_sum_per_unit": (
        "сумма по колонке {column}, отдельно по каждому значению {unit_column}",
        "the sum of column {column}, separately for each value of {unit_column}",
    ),
    "rd_sum_in_unit": ("сумма по колонке {column} в единице {unit}", "the sum of column {column} in {unit}"),
    "rd_sum_pinned_unit": (
        "сумма по колонке {column} при одном значении {unit_column}, выбранном отбором",
        "the sum of column {column} for a single value of {unit_column} picked by a filter",
    ),
    "rd_sum_unit_mixed": (
        "сумма по колонке {column} по всем значениям {unit_column} вместе",
        "the sum of column {column} over all values of {unit_column} together",
    ),
    "rd_sum_balance_dates": (
        "сумма по колонке {column} по всем датам среза ({date}) вместе",
        "the sum of column {column} over all snapshot dates ({date}) together",
    ),
    "rd_sum_balance_day": ("сумма по колонке {column} на одну дату среза", "the sum of column {column} on a single snapshot date"),
    "rd_avg": ("среднее по колонке {column} по строкам", "the average of column {column} over rows"),
    "rd_avg_ratio": (
        "среднее отношения {num} к {den} по строкам, а не отношение сумм",
        "the average over rows of {num} divided by {den}, not the ratio of sums",
    ),
    "rd_ratio_of_sums": ("отношение суммы по колонке {num} к сумме по колонке {den}", "the sum of column {num} divided by the sum of column {den}"),
    "rd_min": ("наименьшее значение колонки {column}", "the smallest value of column {column}"),
    "rd_max": ("наибольшее значение колонки {column}", "the largest value of column {column}"),
    "rd_plain": ("значение колонки {column} (по нему разбиты итоги)", "the value of column {column} (the totals are split by it)"),
    "rd_over_join": ("{inner}, по строкам соединения таблиц {tables}", "{inner}, over the rows of the join of tables {tables}"),
    "rd_unit_some": (
        "сумма по колонке {column} по нескольким значениям {unit_column} вместе (в запросе есть отбор по {unit_column})",
        "the sum of column {column} over several values of {unit_column} together (the query has a filter on {unit_column})",
    ),
    "rd_dates_some": (
        "сумма по колонке {column} по нескольким датам среза ({date}) вместе (в запросе есть отбор по {date})",
        "the sum of column {column} over several snapshot dates ({date}) together (the query has a filter on {date})",
    ),
    "rd_only_where": ("{inner}, только строки, где {cond}", "{inner}, only rows where {cond}"),
    "rd_divided": ("{inner}, делённая на {number}", "{inner}, divided by {number}"),
    "rd_multiplied": ("{inner}, умноженная на {number}", "{inner}, multiplied by {number}"),
    "rd_rounded": ("{inner}, округлённая до {digits} знаков", "{inner}, rounded to {digits} decimal places"),
    "rd_or_zero": ("{inner} (если строк нет — 0)", "{inner} (0 if there are no rows)"),
})

# --- знания о шагах анализа (текст знания, выведенного из запроса шага) --------------------------------------------
add({
    "stp_count_distinct": (
        "Число уникальных значений: складывать по группам нельзя, одно значение может попасть в несколько групп",
        "A count of distinct values: it cannot be added up across groups, because one value can fall into several groups",
    ),
    "stp_count": (
        "Количество записей: по непересекающимся группам его можно складывать",
        "A record count: it can be added up across non-overlapping groups",
    ),
    "stp_avg": (
        "Среднее или отношение по группам: складывать нельзя, у групп разный вес",
        "An average or ratio per group: it cannot be added up, the groups have different weights",
    ),
    "stp_minmax": (
        "Наименьшее или наибольшее по группе: сумма таких значений по группам редко что-то значит",
        "The smallest or largest value per group: a sum of such values across groups rarely means anything",
    ),
    "stp_date_main": ("Главная дата, округлённая в шаге {step}", "The main date, rounded in step {step}"),
    "stp_grain": ("Зерно шага: одна строка на ({cols})", "Grain of the step: one row per ({cols})"),
    "stp_result": ("Результат шага {step}", "The result of step {step}"),
    "stp_unit_col": ("Единица лежит в колонке {col} шага", "The unit is in column {col} of the step"),
    "stp_unit_pinned": ("Единица зафиксирована отбором: {value}", "The unit is fixed by a filter: {value}"),
})

# --- повторы строк целиком (факт таблицы duplicate_rows и ответ человека duplicates_policy) -----------------------
add({
    "dup_rows": (
        "В данных {table} {dup} из {rows} строк записаны дважды, поэтому суммы и число строк завышены.",
        "In {table} {dup} of {rows} rows are recorded twice, so the sums and the row count are too high.",
    ),
    "dup_rows_answer": (
        "Вы решили считать повторы в {table} один раз, но запрос их не убирает ({dup} из {rows} строк): числа завышены.",
        "You decided to count repeats in {table} once, but the query does not remove them ({dup} of {rows} rows): the numbers are too high.",
    ),
    "fix_dup_rows": (
        "Уберите повторы до подсчёта: возьмите SELECT DISTINCT * в подзапросе или считайте COUNT(DISTINCT идентификатор)",
        "Remove the repeats before counting: use SELECT DISTINCT * in a subquery or COUNT(DISTINCT identifier)",
    ),
    "pass_dup_decision": (
        "Повторы строк в таблице {table} оставлены по решению человека: они считаются как есть",
        "Repeated rows in table {table} are kept by a person's decision: they are counted as they are",
    ),
})

add({
    "dup_removed_answer": (
        "Вы решили оставлять повторы в {table} как есть, а запрос их убирает: число не соответствует вашему решению.",
        "You decided to keep the repeats in {table} as they are, but the query removes them: the number does not follow your decision.",
    ),
    "fix_dup_removed": (
        "Считайте таблицу без SELECT DISTINCT * или измените ответ про повторы",
        "Count the table without SELECT DISTINCT * or change the answer about repeats",
    ),
})

add({
    "dup_subset": (
        "Запрос оставляет только разные сочетания колонок ({cols}), поэтому разные записи {table} с одинаковым {column} сливаются в одну и пропадают из итога.",
        "The query keeps only different combinations of columns ({cols}), so different records of {table} with the same {column} merge into one and drop out of the total.",
    ),
    "dup_subset_unknown": (
        "Подзапрос оставляет различные сочетания колонок без ключа записи, а ключ таблицы {table} в знаниях не назван: нельзя сказать, "
        "не склеились ли разные записи с одинаковым {column}.",
        "A subquery keeps distinct combinations of columns without a record key, and the key of table {table} is not named in knowledge: it is unknown "
        "whether different records with the same {column} were merged.",
    ),
    "fix_dup_subset": (
        "Добавьте в SELECT DISTINCT или GROUP BY ключ записи либо все колонки таблицы; чтобы убрать только полные повторы, возьмите SELECT DISTINCT *",
        "Add the record key or all table columns to SELECT DISTINCT or GROUP BY; to remove only full repeats use SELECT DISTINCT *",
    ),
    "dup_distinct_measure": (
        "Запрос убирает одинаковые значения {column}, а в {table} разные записи могут иметь одно значение: сумма или среднее занижены.",
        "The query drops equal values of {column}, but different records of {table} may share a value: the sum or average is too low.",
    ),
    "fix_dup_distinct": (
        "Уберите DISTINCT из агрегата; если нужно убрать повторы записей, сделайте это подзапросом SELECT DISTINCT * или по ключу записи",
        "Remove DISTINCT from the aggregate; to remove repeated records, do it in a SELECT DISTINCT * subquery or by the record key",
    ),
    "dup_unproven": (
        "В {table} есть повторные строки, и запрос убирает их так, что нельзя доказать, что на каждую запись осталась ровно одна строка: не назван признак, по которому записи отличаются.",
        "{table} has repeated rows and the query removes them in a way that cannot prove exactly one row is left per record: the feature that tells records apart is not named.",
    ),
    "fix_dup_unproven": (
        "Уберите повторы через SELECT DISTINCT * или назовите в знаниях ключ записи без повторов",
        "Remove the repeats with SELECT DISTINCT * or name the record key without repeats in knowledge",
    ),
})

add({
    "dup_overlap": (
        "Данные в {table} и {other} пересекаются: {rows} строк есть в обеих, поэтому при объединении они посчитаны дважды.",
        "The data in {table} and {other} overlap: {rows} rows are in both, so after combining they are counted twice.",
    ),
    "dup_overlap_answer": (
        "Вы решили брать одинаковые строки {table} и {other} один раз, но объединение берёт их дважды ({rows} строк): число завышено.",
        "You decided to take identical rows of {table} and {other} once, but the combination takes them twice ({rows} rows): the number is too high.",
    ),
    "dup_overlap_no": (
        "Вы решили, что {table} и {other} складывать нельзя, а запрос их объединяет.",
        "You decided that {table} and {other} must not be added together, but the query combines them.",
    ),
    "fix_dup_overlap_no": (
        "Возьмите только одну из таблиц или измените ответ про объединение",
        "Use only one of the tables or change the answer about combining them",
    ),
    "fix_dup_overlap": (
        "Возьмите UNION вместо UNION ALL (все колонки) или уберите из одной таблицы строки, которые есть в другой",
        "Use UNION instead of UNION ALL (all columns) or drop from one table the rows that are in the other",
    ),
    "pass_union_decision": (
        "Таблицы {table} и {other} объединены целиком по решению человека: одинаковые строки считаются разными записями",
        "Tables {table} and {other} are combined in full by a person's decision: identical rows are counted as different records",
    ),
    "dup_unproven_assumed": (
        "В таблице {table} есть повторы строк, и запрос убирает их по ключу записи, который программа только предполагает: "
        "пока человек не подтвердит ключ, нельзя доказать, что осталась ровно одна строка на запись.",
        "Table {table} has repeated rows and the query removes them by a record key that the program only assumes: "
        "until a person confirms the key it cannot be proven that exactly one row per record remains.",
    ),
    "fix_dup_unproven_assumed": (
        "Подтвердите ключ записи без повторов в знаниях или уберите повторы через SELECT DISTINCT *",
        "Confirm the record key without repeats in knowledge or remove the repeats with SELECT DISTINCT *",
    ),
})

add({
    "pass_different_decision": (
        "Таблицы {table} и {other} разные по решению человека: совпадающие строки считаются разными записями",
        "Tables {table} and {other} are different by a person's decision: matching rows are counted as different records",
    ),
})

add({
    "unit_answer_separate_mixed": (
        "Вы ответили, что {table}.{column} нужно считать отдельно по каждому значению {ucol}, а запрос складывает все значения вместе.",
        "You answered that {table}.{column} must be counted separately for each value of {ucol}, but the query adds all values together.",
    ),
    "unit_answer_separate_convert": (
        "Вы ответили, что {table}.{column} нужно считать отдельно по каждому значению {ucol}, а запрос приводит суммы к одной единице.",
        "You answered that {table}.{column} must be counted separately for each value of {ucol}, but the query converts the amounts to one unit.",
    ),
    "unit_answer_convert_mixed": (
        "Вы ответили, что {table}.{column} нужно привести к одной единице, а запрос складывает значения разных {ucol} без приведения.",
        "You answered that {table}.{column} must be converted to one unit, but the query adds values of different {ucol} without converting them.",
    ),
    "unit_answer_convert_separate": (
        "Вы ответили, что {table}.{column} нужно привести к одной единице, а запрос берёт одно значение {ucol} или считает по каждому отдельно, без приведения.",
        "You answered that {table}.{column} must be converted to one unit, but the query takes one value of {ucol} or counts each separately, without converting.",
    ),
    "fix_unit_answer_separate": (
        "Добавьте отбор {ucol} = '<одна валюта>' или группировку по {ucol}",
        "Add a filter {ucol} = '<one currency>' or group by {ucol}",
    ),
    "fix_unit_answer_convert": (
        "Приведите суммы к одной единице (по курсу или коэффициенту: соедините с таблицей и умножьте) или измените ответ",
        "Convert the amounts to one unit (by a rate or a factor: join the table and multiply) or change the answer",
    ),
    "pass_currency_decision": (
        "Значения {column} в разных единицах или валютах {table} складываются как есть по решению человека",
        "Values of {column} in different units or currencies of {table} are added as they are by a person's decision",
    ),
})

add({
    "vc_latest_but_at": (
        "Вы ответили, что из {ptab} нужна последняя версия, а запрос берёт версию на дату {date}: числа за прошлые даты посчитаны по новому значению.",
        "You answered that the latest version of {ptab} is needed, but the query takes the version on the date {date}: past dates are counted with the new value.",
    ),
    "vc_at_but_latest": (
        "Вы ответили, что версия из {ptab} берётся на дату {want}, а запрос берёт последнюю: старые операции посчитаны по новому значению.",
        "You answered that the version of {ptab} is taken on the date {want}, but the query takes the latest one: old operations are counted with the new value.",
    ),
    "vc_at_other_date": (
        "Вы ответили, что версия из {ptab} берётся на дату {want}, а запрос берёт её на дату {date}.",
        "You answered that the version of {ptab} is taken on the date {want}, but the query takes it on the date {date}.",
    ),
    "vc_const": (
        "Вы ответили про выбор версии из {ptab}, а запрос берёт версию на фиксированную дату или параметр, не связанные с датой операции.",
        "You answered about choosing the version of {ptab}, but the query takes the version on a fixed date or parameter not tied to the operation date.",
    ),
    "vc_unknown": (
        "Вы ответили про выбор версии из {ptab}, но способ выбора версии в запросе проверка не разобрала.",
        "You answered about choosing the version of {ptab}, but the check could not analyse how the query selects the version.",
    ),
    "fix_vc_latest": (
        "Возьмите последнюю версию {ptab} (например, где конец периода пуст) или измените ответ",
        "Take the latest version of {ptab} (for example where the period end is empty) or change the answer",
    ),
    "fix_vc_at": (
        "Выберите версию {ptab} на дату {want}: условие «дата >= начало AND дата < конец» или равенство дат, либо измените ответ",
        "Select the version of {ptab} on the date {want}: the condition \"date >= start AND date < end\" or equality of dates, or change the answer",
    ),
    "fix_vc_unknown": (
        "Запишите выбор версии простым условием на колонки версии таблицы или сверьте его с ответом вручную",
        "Write the version choice as a plain condition on the version columns of the table or check it against the answer by hand",
    ),
})

add({
    "word_last": ("последнюю", "the latest"),
    "word_first": ("первую", "the first"),
    "vp_all_but_one": (
        "Вы ответили, что в таблице {table} нужно считать все версии ({cols}), а запрос берёт только {pick} версию каждой записи.",
        "You answered that all versions ({cols}) of table {table} must be counted, but the query takes only {pick} version of each record.",
    ),
    "vp_missing": (
        "Вы ответили, что в таблице {table} нужна {pick} версия записи ({cols}), а запрос берёт все версии: одна запись посчитана несколько раз.",
        "You answered that {pick} version of a record ({cols}) of table {table} is needed, but the query takes all versions: one record is counted several times.",
    ),
    "vp_other": (
        "Вы ответили, что в таблице {table} нужна {want} версия записи ({cols}), а запрос берёт {got}.",
        "You answered that {want} version of a record ({cols}) of table {table} is needed, but the query takes {got}.",
    ),
    "vp_unknown": (
        "Вы ответили про выбор версии записи в таблице {table} ({cols}), но способ выбора версии в запросе проверка не разобрала.",
        "You answered about choosing the version of a record in table {table} ({cols}), but the check could not analyse how the query selects the version.",
    ),
    "fix_vp_all": (
        "Уберите отбор версии (считайте все строки) или измените ответ",
        "Remove the version selection (count all rows) or change the answer",
    ),
    "fix_vp_pick": (
        "Оставьте {pick} версию на запись: MAX или MIN версии, row_number() с отбором = 1 по порядку версии, либо измените ответ",
        "Keep {pick} version per record: MAX or MIN of the version, row_number() filtered to 1 by the version order, or change the answer",
    ),
    "fix_vp_unknown": (
        "Запишите выбор версии простым приёмом (MAX или MIN версии, row_number() с отбором = 1) или сверьте его с ответом вручную",
        "Write the version choice as a plain form (MAX or MIN of the version, row_number() filtered to 1) or check it against the answer by hand",
    ),
})

add({
    "rule_missing": (
        "Вы ответили, что в таблице {table} строки, не подходящие под условие «{cond}», исключаются всегда, а запрос их не исключает.",
        "You answered that rows of table {table} not matching the condition \"{cond}\" are always excluded, but the query does not exclude them.",
    ),
    "fix_rule_missing": ("Добавьте условие {cond} или измените ответ", "Add the condition {cond} or change the answer"),
    "rule_unclear": (
        "Вы ответили, что в таблице {table} строки, не подходящие под условие «{cond}», исключаются всегда; запрос отбирает по тем же колонкам иначе, и проверка не может сказать, то ли это условие.",
        "You answered that rows of table {table} not matching the condition \"{cond}\" are always excluded; the query filters on the same columns differently and the check cannot tell whether it is the same condition.",
    ),
    "fix_rule_unclear": ("Запишите условие в виде {cond} или сверьте с ответом вручную", "Write the condition as {cond} or check it against the answer by hand"),
    "rule_stale": (
        "Вы ответили, что значения в таблице {table} изменились и условие «{cond}» устарело, а запрос его использует: отбор вернёт не то, что раньше.",
        "You answered that the values in table {table} changed and the condition \"{cond}\" is stale, but the query uses it: the filter will return something else than before.",
    ),
    "fix_rule_stale": ("Уберите условие {cond} или обновите его под новые значения", "Remove the condition {cond} or update it to the new values"),
    "pass_rule_decision": (
        "Условие «{cond}» по таблице {table} ничего не отбирает или отбирает всё по решению человека",
        "The condition \"{cond}\" on table {table} selects nothing or everything by a person's decision",
    ),
})

add({
    "lost_known": (
        "Внутреннее соединение {table} с {other} теряет строки: по знаниям {rows} строк {table} не найдены в {other} по ({cols}), в итог они не войдут (пустых ключей может быть ещё больше).",
        "The inner join of {table} with {other} loses rows: knowledge says {rows} rows of {table} are not found in {other} by ({cols}) and will not enter the total (there may be more rows with an empty key).",
    ),
    "lost_proven": (
        "Внутреннее соединение {table} с {other} потеряло {rows} из {of} строк {table}: по ({cols}) пары нет или ключ пуст.",
        "The inner join of {table} with {other} lost {rows} of {of} rows of {table}: there is no match by ({cols}) or the key is empty.",
    ),
    "lost_proven_sum": (
        "Внутреннее соединение {table} с {other} потеряло {rows} из {of} строк {table} на сумму {sum:dec}: по ({cols}) пары нет или ключ пуст, в итог они не вошли.",
        "The inner join of {table} with {other} lost {rows} of {of} rows of {table}, {sum:dec} in total: there is no match by ({cols}) or the key is empty, so they are not in the result.",
    ),
    "lost_proven_sum_unit": (
        "Внутреннее соединение {table} с {other} потеряло {rows} из {of} строк {table} на сумму {sum:dec} {unit}: по ({cols}) пары нет или ключ пуст, в итог они не вошли.",
        "The inner join of {table} with {other} lost {rows} of {of} rows of {table}, {sum:dec} {unit} in total: there is no match by ({cols}) or the key is empty, so they are not in the result.",
    ),
    "lost_keep": (
        "Вы ответили, что строки {table} без пары в {other} нужно оставлять, а внутреннее соединение их теряет ({rows} строк).",
        "You answered that rows of {table} without a match in {other} must be kept, but the inner join loses them ({rows} rows).",
    ),
    "lost_data_error": (
        "Вы ответили, что строки {table} без пары в {other} — ошибка данных, которую нужно показать отдельно, а соединение молча их теряет ({rows} строк).",
        "You answered that rows of {table} without a match in {other} are a data error to be shown separately, but the join silently loses them ({rows} rows).",
    ),
    "lost_no_relation": (
        "Связь {table} с {other} по ({cols}) в знаниях не описана: нельзя сказать, теряет ли внутреннее соединение строки.",
        "The relation of {table} to {other} by ({cols}) is not described in knowledge: it is unknown whether the inner join loses rows.",
    ),
    "lost_nulls": (
        "Ключ ({cols}) таблицы {table} допускает пусто: сколько строк потеряет внутреннее соединение с {other}, по знаниям не сказать.",
        "The key ({cols}) of table {table} allows empty values: knowledge cannot say how many rows the inner join with {other} loses.",
    ),
    "lost_probe_failed": (
        "Потерю строк при соединении проверить не удалось: {reason}.",
        "Could not check the rows lost in the join: {reason}.",
    ),
    "fix_lost": (
        "Замените JOIN на LEFT JOIN {other}, чтобы строки без пары остались, или принесите ответ про такие строки",
        "Replace JOIN with LEFT JOIN {other} so that rows without a match stay, or give an answer about such rows",
    ),
    "fix_lost_data_error": (
        "Покажите строки без пары в {other} отдельно (LEFT JOIN … WHERE пара IS NULL) и не складывайте с итогом",
        "Show the rows without a match in {other} separately (LEFT JOIN … WHERE match IS NULL) and do not add them to the total",
    ),
    "fix_lost_count": (
        "Посчитайте, сколько строк не нашли пару в {other} (в том числе с пустым ключом), и опишите связь в знаниях",
        "Count how many rows have no match in {other} (including empty keys) and describe the relation in knowledge",
    ),
    "turned_inner": (
        "LEFT JOIN {table} превращён во внутренний: условие {cond} в WHERE по правой таблице отбрасывает строки без пары.",
        "LEFT JOIN {table} turned into an inner join: the condition {cond} in WHERE on the right table drops rows without a match.",
    ),
    "fix_turned_inner": (
        "Перенесите условие {cond} в ON соединения или замените LEFT JOIN на JOIN, если пара нужна",
        "Move the condition {cond} into the join's ON or replace LEFT JOIN with JOIN if a match is required",
    ),
    "pass_dangling_decision": (
        "Строки {table} без пары в {other} исключаются соединением по решению человека",
        "Rows of {table} without a match in {other} are excluded by the join by a person's decision",
    ),
})

add({
    "turned_inner_positive": (
        "LEFT JOIN {table} здесь работает как обычный JOIN: условие {cond} по правой таблице оставляет только строки с парой.",
        "LEFT JOIN {table} works here like a plain JOIN: the condition {cond} on the right table keeps only rows that have a match.",
    ),
    "pass_filtered_decision": (
        "Строки {table} без пары в {other} ({rows}) в расчёт не входят: отбор по {other} их исключает",
        "Rows of {table} without a match in {other} ({rows}) are not counted: the filter on {other} excludes them",
    ),
})

add({
    "pass_shift_year_back": ("Период сдвинут на {n:год|года|лет} назад", "The period is shifted back by {n:year|years}"),
    "pass_shift_year_fwd": ("Период сдвинут на {n:год|года|лет} вперёд", "The period is shifted forward by {n:year|years}"),
    "pass_shift_month_back": ("Период сдвинут на {n:месяц|месяца|месяцев} назад", "The period is shifted back by {n:month|months}"),
    "pass_shift_month_fwd": ("Период сдвинут на {n:месяц|месяца|месяцев} вперёд", "The period is shifted forward by {n:month|months}"),
    "pass_shift_day_back": ("Период сдвинут на {n:день|дня|дней} назад", "The period is shifted back by {n:day|days}"),
    "pass_shift_day_fwd": ("Период сдвинут на {n:день|дня|дней} вперёд", "The period is shifted forward by {n:day|days}"),
    "per_all_time": (
        "Колонка «{column}» посчитана за всё время: отбор по периоду на её строки не действует, а период в запросе применён.",
        "Column \"{column}\" is computed for all time: the period filter does not apply to its rows, while the period is applied in the query.",
    ),
})

add({
    "pr_slow": (
        "проверка заняла бы больше {seconds} с, то есть втрое дольше самого запроса, и остановлена",
        "the check would take longer than {seconds} s, three times longer than the query itself, and was stopped",
    ),
})

add({
    "pass_pairs_decision": (
        "Соединение {table} с {other} ищет пары событий: считаются только строки, у которых нашлась пара",
        "The join of {table} with {other} looks for pairs of events: only rows that have a pair are counted",
    ),
})

add({
    "date_main_unconfirmed": (
        "В {table} несколько дат: {dates}. Запрос считает по {date}, программа тоже считает её главной, но вы это не подтвердили.",
        "Table {table} has several dates: {dates}. The query counts by {date}; the program also takes it as the main one, but you have not confirmed it.",
    ),
    "fix_date_confirm": (
        "Подтвердите, что период считается по {date}, или назовите другую главную дату",
        "Confirm that the period is counted by {date}, or name another main date",
    ),
    "date_other_assumed": (
        "Запрос считает по {column}. Программа предполагает, что главная дата таблицы {table} — {main}, но вы это не подтвердили. Какая нужна?",
        "The query counts by {column}. The program assumes that the main date of table {table} is {main}, but you have not confirmed it. Which one is needed?",
    ),
    "fix_date_other_assumed": (
        "Скажите, по какой дате считать период: {column} или {main}",
        "Say which date the period is counted by: {column} or {main}",
    ),
})

add({
    "how_assumed": ("по предположению программы, вы это не подтвердили", "by the program's assumption, you have not confirmed it"),
    "bal_how_assumed": ("по предположению программы похожа на остаток, вы это не подтвердили", "looks like a balance by the program's assumption, you have not confirmed it"),
})
