"""Смысл колонок, который выводится из типов, ключей и данных: периоды действия, версии строк, несуммируемые величины,
неденежные единицы, устойчивость значений от даты к дате.

Имя колонки только усиливает догадку (слова из нескольких языков и отраслей) и никогда не решает один. Что не доказано
данными, остаётся ``assumed``; ложное утверждение хуже пропуска. Формат знаний — ТЗ 4.2, «Дополнение 26.12.2026».
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from typing import Any

from analyst.contracts import FactKind, FactStatus
from analyst.knowledge import fields as F
from analyst.knowledge.answers import Opt, add, edit, reject
from analyst.text import M
from analyst.knowledge.model import fact_id, quote_ident
from analyst.knowledge.schema import ColumnSchema, TableSchema

# --- слова (усиление, не основание): несколько языков, несколько отраслей -----------------------------------------------

START_NAME = re.compile(
    r"(^|[_\s(])(from|start|begin|beg|since|valid_?from|effective|eff|с|нач\w*|дата_?с|von|ab|desde|dal?|du|sdt|d_?from|dfrom|begda)($|[_\s)\d.,;:])",
    re.I,
)
END_NAME = re.compile(
    r"(^|[_\s(])(to|end|until|till|valid_?to|expir\w*|по|кон\w*|дата_?по|bis|hasta|au|al|edt|d_?to|dto|endda)($|[_\s)\d.,;:])", re.I
)
NOT_VERSION_NAME = re.compile(r"line|row|pos|floor|level|quarter|qtr|score|grade|mark|rating|rank|month|day|year|week|hour|seq|строк|позици|этаж|уров|квартал|оценк|балл|рейтинг|месяц|день|год|недел|час|порядк", re.I)
VERSION_NAME = re.compile(r"version|(^|[_\s(])ver($|[_\s)\d.,;:])|(^|[_\s(])rev(ision)?($|[_\s)\d.,;:])|attempt|(^|[_\s(])try($|_)|retry|верси|попыт|ревиз|intento|versuch|tentative|versione", re.I)

SCORE_NAME = re.compile(
    r"(^|[_\s(])(score|scores|rating|ratings|grade|grades|mark|marks|note|bal|ball|punkte|puntaje|punteggio|noten)($|[_\s)\d.,;:])|балл|оценк|рейтинг",
    re.I,
)
TEMP_NAME = re.compile(
    r"(^|[_\s(])(temp|temperature|temperatur|temperatura|température|celsius|fahrenheit)($|[_\s)\d.,;:])|температур|градус|°", re.I
)
RATIO_NAME = re.compile(
    r"(^|[_\s(])(ratio|share|rate|pct|percent|percentage|prc|proportion|anteil|prozent|porcent\w*|taux|rapport|tasa|koef\w*)($|[_\s)\d.,;:])|"
    r"дол[яи]($|[_\s,.)])|процент|проц\.|коэф|%|скидк|наценк|марж|discount|margin|markup",
    re.I,
)
PRICE_NAME = re.compile(
    r"(^|[_\s(])(unit_?price|price|cena|precio|preis|prix|prezzo|tarif|tariff|stavka|rate_per|per_unit)($|[_\s)\d.,;:])|цена|тариф|ставк|за_единиц",
    re.I,
)
UNIT_COLUMN_NAME = re.compile(r"(^|[_\s(])(unit|units|uom|measure|ei)($|[_\s)\d.,;:])|едини|измер|мера", re.I)

# имя колонки, которая не показатель: ключ, код, номер, индекс — их не суммируют
NOT_MEASURE_NAME = re.compile(
    r"(^|[_\s])(id|uuid|guid|code|cod|num|number|no|nr|zip|postal|index|idx|ref|key|sku|inn|bin|sk|bk|fk)($|[_\s\d])|_id$|(^|[_\s])id$|номер|код|идентиф|артикул|индекс|№", re.I)
PERCENT_UNITS = ("процент", "percent", "%")

# единицы по имени или комментарию: (шаблон, название единицы)
UNIT_TOKENS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p, re.I), u)
    for p, u in (
        (r"(^|[_\s(,/])(грамм\w*|grams?)($|[_\s)\d.,;:])|[,/(]\s*(гр?|g)\s*\)?$", "грамм"),
        (r"(^|[_\s(,/])(м3|м³|m3|m³|куб\w*)($|[_\s)\d.,;:])", "м³"),
        (r"(^|[_\s(,/])(м2|м²|m2|m²|кв\.?\s?м\w*)($|[_\s)\d.,;:])", "м²"),
        (r"(^|[_\s(,/])(мл|ml|миллилитр\w*)($|[_\s)\d.,;:])", "миллилитр"),
        (r"(^|[_\s(,/])(см|cm|сантиметр\w*)($|[_\s)\d.,;:])", "сантиметр"),
        (r"(^|[_\s(,/])(мм|mm|миллиметр\w*)($|[_\s)\d.,;:])", "миллиметр"),
        (r"[,/(]\s*(м|m)\s*\)?$", "метр"),
        (r"[,/(]\s*(т|t)\s*\)?$", "тонна"),
        (r"[,/(]\s*(л|l)\s*\)?$", "литр"),
        (r"(^|[_\s(])(hours?|hrs?|h|час\w*|stunden?|heures?|horas?|saat)($|[_\s)\d.,;:])", "час"),
        (r"(^|[_\s(])(min(ute)?s?|мин\w*|minuten|minutes)($|[_\s)\d.,;:])", "минута"),
        (r"(^|[_\s(])(sec(ond)?s?|сек\w*|sekunden|segundos|secondes)($|[_\s)\d.,;:])", "секунда"),
        (r"(^|[_\s(])(days?|дн\w*|tage|jours?|dias?|días)($|[_\s)\d.,;:])", "день"),
        (r"(^|[_\s(])(pct|percent\w*|процент\w*|prozent|porcent\w*|pourcent\w*)($|[_\s)\d.,;:])|%", "процент"),
        (r"(^|[_\s(])(deg(rees?)?|celsius|градус\w*|grad|°c)($|[_\s)\d.,;:])|°", "градус"),
        (r"(^|[_\s(])(kg|кг|kilo\w*|килограмм\w*)($|[_\s)\d.,;:])", "кг"),
        (r"(^|[_\s(])(tons?|tonnes?|тонн\w*)($|[_\s)\d.,;:])", "тонна"),
        (r"(^|[_\s(])(liters?|litres?|литр\w*|ltr)($|[_\s)\d.,;:])", "литр"),
        (r"(^|[_\s(])(meters?|metres?|метр\w*)($|[_\s)\d.,;:])", "метр"),
        (r"(^|[_\s(])(km|км|kilometers?|километр\w*)($|[_\s)\d.,;:])", "километр"),
        (r"(^|[_\s(])(pcs|pieces?|шт|штук\w*|stück|stuck|unidades?)($|[_\s)\d.,;:])", "штука"),
    )
)

# деньги: единица называется в самом названии колонки после запятой, косой черты или скобки («Цена, руб»); в комментариях и в
# словах вроде rate_to_kzt валюту не ищем — это решает колонка с валютой
MONEY_UNIT_NAME: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[,/(]\s*(руб\w*|rub|rur|₽)\s*\)?$", re.I), "рубль"),
    (re.compile(r"[,/(]\s*(тенге|тг|kzt|tenge|₸)\s*\)?$", re.I), "тенге"),
)

# коды валют ISO 4217 отдельным словом в имени денежной колонки (amount_kzt, sum_usd, Цена RUB): единица как предположение «по имени
# колонки». Часть кодов совпадает с обычными словами (try, all, top, mad, cup): у денежной колонки это всё равно валюта, у остальных — нет.
ISO_CURRENCIES = frozenset(
    """
    kzt rub usd eur gbp cny uah byn uzs kgs tjs azn amd gel mdl try pln czk huf ron bgn rsd chf sek nok dkk isk jpy krw inr pkr bdt thb vnd idr
    myr sgd hkd twd php aud nzd cad mxn brl ars clp cop pen zar egp aed sar qar kwd ils irr
    """.split()
)
ISO_ORDINARY_WORDS = frozenset({"try", "all", "top", "mad", "cup", "pen", "sar", "ron", "amd", "cop", "mdl", "bgn", "thb"})  # обычные слова


def iso_currency_in_name(name: str) -> str | None:
    """Код валюты отдельным словом имени денежной колонки; None — нет или колонка не денежная."""
    if not _MONEY_LIKE.search(name):
        return None
    words = [w for w in re.split(r"[^0-9A-Za-zА-Яа-я]+|(?<=[a-zа-я])(?=[A-ZА-Я])", name) if w]
    if len(words) < 2:
        return None
    for w in words:
        lw = w.lower()
        if lw in ISO_CURRENCIES and (lw not in ISO_ORDINARY_WORDS or w.isupper()):  # try, all, top… — только если написано заглавными
            return lw.upper()
    return None


# значения колонки-единицы и названия единиц в справочнике единиц
UNIT_VOCAB = frozenset(
    """
    kg g mg t ton tons tonne л l lt ltr ml m cm mm km m2 m3 м м2 м3 см мм км шт pcs pc ea each unit units кг г т мл
    h hr hrs hour hours час часов ч min mins minute minutes мин s sec secs second seconds сек с d day days дн день
    % pct percent процент проц °c °f c f deg degree degrees градус
    stk stück st uds pza box boxes упак пач
    """.split()
)
UNIT_WORDS = frozenset(
    """
    hour hours час часы минута minute minutes секунда second seconds день day days неделя week месяц month год year
    kilogram kilograms килограмм gram грамм ton tonne тонна liter litre литр meter metre метр kilometer километр piece pieces
    штука штуки percent процент degree градус celsius stunde stunden minuten sekunden tag tage heure heures jour jours hora horas
    """.split()
)
SQL_LANGS = ("sql",)


def _entity_sql(cols: list[str]) -> str:
    q = ", ".join(quote_ident(c) for c in cols)
    return f"({q})" if len(cols) > 1 else q


class SemanticsMixin:
    """Подмешивается в ``Discoverer``; опирается на его ``prof``, ``keys``, ``out``, ``q`` и ``_ask``."""

    # --- периоды действия ---------------------------------------------------------------------------------------------

    async def _periods(self, t: TableSchema) -> None:
        prof = self.prof[t.name]  # type: ignore[attr-defined]
        n = prof.n
        real = [c for c, f in self._date_columns(t) if f in ("date", "timestamp")][:6]  # type: ignore[attr-defined]
        found: dict[str, Any] = {}
        self.periods[t.name] = found  # type: ignore[attr-defined]
        if n < 4 or len(real) < 2:
            return
        pairs = list(itertools.permutations(real, 2))
        parts = []
        for i, (a, b) in enumerate(pairs):
            qa, qb = quote_ident(a.name), quote_ident(b.name)
            parts.append(f"count(*) filter (where {qa} <= {qb}) as le{i}")
            parts.append(f"count(*) filter (where {qa} is not null and {qb} is not null) as bt{i}")
        row = (await self.q(f"select {', '.join(parts)} from {prof.src}"))[0]  # type: ignore[attr-defined]
        cands = [(a, b) for i, (a, b) in enumerate(pairs) if row[f"bt{i}"] >= 5 and row[f"le{i}"] / row[f"bt{i}"] >= 0.99]
        best: dict[str, Any] | None = None
        rejected: list[tuple[ColumnSchema, ColumnSchema]] = []
        for a, b in cands:
            info = await self._period_evidence(t, a, b)
            if info is not None and (best is None or info["score"] > best["score"]):
                best = info
            if info is None:
                rejected.append((a, b))
        # Начало и конец одного события (обе даты почти всегда заполнены, начало не позже конца, цепочки по сущности нет):
        # это длительность, а не период действия. Конец — «другая» дата с парой, начало может быть главной.
        events: dict[str, str] = {}
        for a, b in rejected:
            if best is not None and best["from"] == a.name and best["to"] == b.name:
                continue
            if prof.cols[a.name].nn >= 0.95 * n and prof.cols[b.name].nn >= (0.85 if self._guessing else 0.95) * n:  # type: ignore[attr-defined]  # в файлах конец события бывает пуст
                prev = events.get(b.name)
                if prev is None or a.ordinal > t.col(prev).ordinal:  # ближайшая по порядку колонок к концу
                    events[b.name] = a.name
        self.event_pairs[t.name] = events  # type: ignore[attr-defined]
        if best is None:
            return
        found.update(best)
        a, b = best["from"], best["to"]
        out = self.out[t.name]  # type: ignore[attr-defined]
        entity = best["entity"]
        out.facts.append(
            self._mk_fact(  # type: ignore[attr-defined]
                t.name,
                FactKind.TABLE,
                ["role", "periods"],
                M("table_periods", a=a, b=b, ent=(M("table_periods_entity", entity=", ".join(entity)) if entity else "")),
                {"role": "периоды", "entity": entity, "overlap": best["overlap"], "from": a, "to": b},
                FactStatus.ASSUMED,
                [{"by": "data", **best["evidence"]}],
                True,
            )
        )

    async def _period_evidence(self, t: TableSchema, a: ColumnSchema, b: ColumnSchema) -> dict[str, Any] | None:
        prof = self.prof[t.name]  # type: ignore[attr-defined]
        n = prof.n
        qa, qb = quote_ident(a.name), quote_ident(b.name)
        cpb = prof.cols[b.name]
        # сущность: колонки ключа без начала периода, а если ключ не содержит начала — лучший одиночный кандидат
        grain = next((f for f in self.out[t.name].facts if f.kind is FactKind.GRAIN), None)  # type: ignore[attr-defined]
        entities: list[list[str]] = []
        if grain is not None and a.name in grain.data["columns"] and len(grain.data["columns"]) > 1:
            entities.append([c for c in grain.data["columns"] if c != a.name])
        elif grain is not None and len(grain.data["columns"]) > 1:
            # ключ не содержит начала периода: сущностью может быть часть ключа
            gc = [c for c in grain.data["columns"] if c not in (a.name, b.name)]
            for size in range(len(gc) - 1, 0, -1):
                entities += [list(x) for x in itertools.combinations(gc, size)]
        # доказательство даёт цепочка (стыки концов и начал), а не доля сущностей с повторами: порог только «не ключ»
        for c in sorted(t.columns, key=lambda c: -(prof.cols[c.name].nd or 0)):
            cp = prof.cols[c.name]
            if c.family in ("int", "text") and cp.nn == n and 2 <= (cp.nd or 0) < n and c.name not in (a.name, b.name) and [c.name] not in entities:
                entities.append([c.name])
        entities = entities[:4]
        evidence: dict[str, Any] = {}
        best: tuple[float, list[str], dict[str, Any]] | None = None
        incl_ok = a.family == "date" and b.family == "date"
        for ent in entities:
            e = _entity_sql(ent)
            ents = ", ".join(quote_ident(c) for c in ent)
            incl = f"count(*) filter (where na = bb + 1) as eq_incl, " if incl_ok else "0 as eq_incl, "
            sql = (
                f"with s as (select {ents}, {qa} as aa, {qb} as bb, lead({qa}) over (partition by {ents} order by {qa}) as na, "
                f"count(*) over (partition by {ents}) as c from {prof.src}) "
                f"select count(*) filter (where na is not null) as pairs, count(*) filter (where na = bb) as eq_excl, {incl}"
                f"count(distinct {e}) filter (where na < bb) as overlap_ents, count(distinct {e}) filter (where c > 1) as multi_ents, "
                f"count(distinct {e}) as ents from s"
            )
            r = (await self.q(sql))[0]  # type: ignore[attr-defined]
            if r["pairs"] < 5:
                continue
            chain = (r["eq_excl"] + r["eq_incl"]) / r["pairs"]
            if chain >= 0.6 and (best is None or chain > best[0]):
                best = (chain, ent, dict(r))
        placeholder = None
        if cpb.max and cpb.max[:4].isdigit() and int(cpb.max[:4]) >= 2099:
            pr = (await self.q(f"select count(*) as k from {prof.src} where {qb} = (select max({qb}) from {prof.src})"))[0]  # type: ignore[attr-defined]
            if pr["k"] >= max(MIN_ROWS_PLACEHOLDER, 0.01 * n):
                placeholder = str(cpb.max)[:10]
        name_hint = bool(START_NAME.search(a.name) and END_NAME.search(b.name))
        nulls_b = n - cpb.nn
        if best is None and placeholder is None and not name_hint:
            return None
        if best is None and placeholder is None and cpb.nn >= 0.95 * n and prof.cols[a.name].nn >= 0.95 * n:
            return None  # только имена, конец почти всегда заполнен, цепочки нет: событие с длительностью, не период
        score = 0.0
        entity: list[str] = []
        overlap = 0.0
        end_incl: bool | None = None
        if best is not None:
            chain, entity, r = best
            score = 2 + chain
            multi = max(r["multi_ents"], 1)
            overlap = round(r["overlap_ents"] / multi, 4)
            excl, incl_n = r["eq_excl"], r["eq_incl"]
            # true/false только по данным: стыков не меньше 10 и один способ у 90% стыков; смешанные стыки или мало пар — null
            joints = excl + incl_n
            if joints >= 10 and incl_n >= 0.9 * joints:
                end_incl = True
            elif joints >= 10 and excl >= 0.9 * joints:
                end_incl = False
            evidence.update({"chain_share": round(chain, 3), "pairs": r["pairs"], "entities": r["ents"]})
        if placeholder is not None:
            score += 1.5
            evidence["placeholder_end"] = placeholder
        if name_hint:
            score += 0.5
            evidence["name_hint"] = f"{a.name} / {b.name}"
        if nulls_b:
            evidence["open_rows"] = nulls_b
        if best is None and placeholder is None:
            # одни имена: пара «с — по», один период на сущность. Основание слабое, но пара — не соперники главной даты
            score = 0.5
        open_end: str | None
        if nulls_b > 0 and (best is not None or nulls_b / n < 0.99):
            open_end = None  # пусто — действует сейчас
        elif placeholder is not None:
            open_end = placeholder
        else:
            open_end = "none"
        return {
            "from": a.name,
            "to": b.name,
            "entity": entity,
            "overlap": overlap,
            "open_end": open_end,
            "end_inclusive": end_incl,
            "score": score,
            "evidence": evidence,
        }

    # --- версии и попытки в составном ключе ----------------------------------------------------------------------------

    async def _versions(self, t: TableSchema) -> None:
        prof = self.prof[t.name]  # type: ignore[attr-defined]
        out = self.out[t.name]  # type: ignore[attr-defined]
        if prof.sample or prof.n < 10:
            return
        sets: list[list[str]] = []
        for k in self.keys.get(t.name, []):  # type: ignore[attr-defined]
            if k.verified and len(k.columns) >= 2:
                sets.append(list(k.columns))
        # случайный составной ключ (например, студент + баллы) мог заслонить настоящий (студент + экзамен + попытка):
        # ищем ключи, в которых есть счётчик с единицы
        sets += await self._counter_keys(t)
        seen: set[tuple[str, ...]] = set()
        for gcols in sets:
            if tuple(sorted(gcols)) in seen:
                continue
            seen.add(tuple(sorted(gcols)))
            if await self._version_claim(t, gcols):
                return
        cands = self._version_candidates.get(t.name)  # type: ignore[attr-defined]
        if cands:
            self._ask_unproven_version(t, cands[0])

    def _ask_unproven_version(self, t: TableSchema, c: dict[str, Any]) -> None:
        """Номер с единицы, исправлений меньшинство, но доказательств нет: факта не пишем, спрашиваем. «Да» — версия подтверждена,
        «нет» — отклонена; оба ответа записывают знание."""
        gcols, v, entity = c["gcols"], c["v"], c["entity"]
        data = {"columns": gcols, "unique": True, "entity": entity, "version": v, "multi_share": round(c["multi_share"], 4)}
        key = ["version", *sorted(gcols)]
        tn = self.sn(t.name)  # type: ignore[attr-defined]
        params = {"t": tn, "v": v, "entity": ", ".join(entity)}
        self._ask(  # type: ignore[attr-defined]
            "row_versions", f"{t.name}|{','.join(sorted(gcols))}",
            M("q_version_unproven", share=c["multi_share"] * 100, **params),
            [
                Opt("yes", M("opt_version_yes", v=v), (add(t.name, FactKind.KEY, key, data, M("dec_version_yes", **params), affects=True),),
                    decision=M("dec_version_yes", **params)),
                Opt("no", M("opt_version_no"), (add(t.name, FactKind.KEY, key, data, M("dec_version_no", **params), rejected=True),),
                    decision=M("dec_version_no", **params)),
            ],
            M("aff_version", t=tn),
            M("why_version_unproven", share=c["multi_share"] * 100),
            80,
            (),
            t.name,
        )

    async def _counter_keys(self, t: TableSchema) -> list[list[str]]:
        """Составные ключи со счётчиком с единицы (сущность — до трёх колонок, в том числе даты). Счётчик версий или попыток
        «ступенькой» убывает: строк с номером 1 больше, чем с номером 2, и так далее; ровные коды (1: 150, 2: 150) не подходят."""
        prof = self.prof[t.name]  # type: ignore[attr-defined]
        n = prof.n
        counters = []
        for c in t.columns:
            cp = prof.cols[c.name]
            if c.family != "int" or cp.nn != n or not 2 <= (cp.nd or 0) <= 20 or _f(cp.min) != 1 or not cp.top:
                continue
            ordered = sorted(((int(v), k) for v, k in cp.top if v is not None), key=lambda x: x[0])
            ks = [k for _, k in ordered]
            if all(a >= b for a, b in zip(ks, ks[1:], strict=False)) and ks[0] > ks[-1]:
                counters.append(c)
        counters.sort(key=lambda c: (not VERSION_NAME.search(c.name), prof.cols[c.name].nd or 0))
        counters = counters[:3]
        pool = [
            c for c in t.columns
            if c.family in ("int", "text", "uuid", "date", "ts") and prof.cols[c.name].nn == n
            and 2 <= (prof.cols[c.name].nd or 0) < (n / 2 if c.family in ("date", "ts") else n)  # почти уникальная метка времени — не сущность
        ][:8]
        found: list[list[str]] = []
        for v in counters:
            others = [c for c in pool if c.name != v.name]
            sets: list[tuple[float, tuple[str, ...]]] = []
            for size in (1, 2, 3):
                for combo in itertools.combinations(others, size):
                    prod = prof.cols[v.name].nd or 1
                    for c in combo:
                        prod *= prof.cols[c.name].nd or 1
                    if prod >= n:
                        sets.append((prod / n, (*[c.name for c in combo], v.name)))
            sets.sort(key=lambda x: (len(x[1]), x[0]))
            take = [cols for _, cols in sets[:24]]  # предел на число запросов: самые «плотные» наборы
            hits = 0
            for cols, (nd, nulls) in await self._unique_batch(t, take):  # type: ignore[attr-defined]
                if nd == n and nulls == 0 and hits < 3:  # случайно уникальный короткий набор не должен заслонить настоящий длинный
                    found.append(list(cols))
                    hits += 1
        return found

    async def _version_claim(self, t: TableSchema, gcols: list[str]) -> bool:
        prof = self.prof[t.name]  # type: ignore[attr-defined]
        out = self.out[t.name]  # type: ignore[attr-defined]
        # счётчик версии: целое с единицы, значений немного (не номер объекта), с названием «версия» вперёд; иначе номер сотрудника
        # в длинном ключе (кто, месяц, вид, версия) принимался бы за счётчик, а настоящий оставался незамеченным
        def _is_counter(v: str) -> bool:
            col, cp = t.col(v), prof.cols[v]
            return col.family == "int" and cp.nd is not None and 2 <= cp.nd <= 30 and _f(cp.min) == 1 and (
                VERSION_NAME.search(v) is not None or not NOT_VERSION_NAME.search(v)  # номер строки, этаж, квартал, оценка — не версия
            )

        for v in sorted((c for c in gcols if _is_counter(c)), key=lambda c: not VERSION_NAME.search(c)):  # порядок колонок ключа сохраняется
            col = t.col(v)
            entity = [c for c in gcols if c != v]
            ents = ", ".join(quote_ident(c) for c in entity)
            qv = quote_ident(v)
            r = (
                await self.q(  # type: ignore[attr-defined]
                    f"select count(*) as ents, count(*) filter (where cnt > 1) as multi, "
                    f"count(*) filter (where cnt > 1 and mn = 1 and mx = cnt) as dense from "
                    f"(select count(*) as cnt, min({qv}) as mn, max({qv}) as mx from {prof.src} group by {ents}) s"
                )
            )[0]
            if r["multi"] < 5 or r["ents"] == 0:
                continue
            multi_share = r["multi"] / r["ents"]
            if r["dense"] / r["multi"] < 0.9:
                continue  # номер не идёт подряд с единицы внутри сущности: не версия и не попытка
            # у версий описательные колонки (название, автор) почти не меняются от строки к строке сущности; у строк состава
            # (позиции заказа) меняются
            # номер строки (уникален по всей таблице, например line_id) у исправления всегда другой: описанием объекта он не бывает
            others = [
                c for c in t.columns
                if c.name not in gcols and c.family in ("text", "int", "date", "uuid") and prof.cols[c.name].nn > 0
                and prof.cols[c.name].nd != prof.n
            ][:6]
            stable = 0
            for c in others:
                qc = quote_ident(c.name)
                s_ = (
                    await self.q(  # type: ignore[attr-defined]
                        f"select count(*) filter (where nd = 1) as same, count(*) as k from "
                        f"(select count(distinct {qc}) as nd from {prof.src} group by {ents} having count(*) > 1) s"
                    )
                )[0]
                if s_["k"] and s_["same"] / s_["k"] >= 0.9:
                    stable += 1
            stable_ratio = stable / len(others) if others else 0.0
            hint = bool(VERSION_NAME.search(v))
            # у попыток меняется всё, но дата идёт вместе с номером: внутри сущности не убывает и у большинства соседних растёт;
            # у строк состава (позиции документа) дата общая
            trend = None
            dcols_ = [c for c in t.columns if c.family in ("date", "ts") and c.name not in gcols and prof.cols[c.name].nn > 0][:3]
            if dcols_:
                lags = ", ".join(f"lag({quote_ident(c.name)}) over w as p{i}" for i, c in enumerate(dcols_))
                cur = ", ".join(f"{quote_ident(c.name)} as d{i}" for i, c in enumerate(dcols_))
                agg = ", ".join(
                    f"count(*) filter (where p{i} is not null and d{i} is not null) as k{i}, "
                    f"count(*) filter (where d{i} >= p{i}) as ge{i}, count(*) filter (where d{i} > p{i}) as gt{i}"
                    for i in range(len(dcols_))
                )
                tr = (
                    await self.q(  # type: ignore[attr-defined]
                        f"select {agg} from (select {cur}, {lags} from {prof.src} window w as (partition by {ents} order by {qv})) s"
                    )
                )[0]
                for i, c in enumerate(dcols_):
                    if tr[f"k{i}"] >= 20 and tr[f"ge{i}"] / tr[f"k{i}"] >= 0.9 and tr[f"gt{i}"] / tr[f"k{i}"] >= 0.5:
                        trend = {"date_column": c.name, "non_decreasing": round(tr[f"ge{i}"] / tr[f"k{i}"], 3), "growing": round(tr[f"gt{i}"] / tr[f"k{i}"], 3)}
                        break
            if not (stable_ratio >= 0.5 or trend or (hint and stable_ratio >= 0.2) or (hint and not others)):
                # доказательств нет (нейтральное имя, даты нет). Молчать нельзя: если исправлений меньшинство, а номер «ступенькой»
                # (единиц намного больше двоек), спрашиваем человека; номер строки документа, этаж, квартал, оценка такими не бывают
                top = {str(k): n for k, n in (prof.cols[v].top or [])}
                ones, twos = top.get("1", 0), top.get("2", 0)
                if multi_share <= 0.5 and twos and ones >= 3 * twos and not NOT_VERSION_NAME.search(v):
                    self._version_candidates.setdefault(t.name, []).append(  # type: ignore[attr-defined]
                        {"gcols": list(gcols), "v": v, "entity": entity, "multi_share": multi_share}
                    )
                continue
            ev = [
                {
                    "by": "data",
                    "multi_share": round(multi_share, 4),
                    "counter_from_one": round(r["dense"] / r["multi"], 3),
                    "stable_columns": f"{stable} из {len(others)}",
                }
            ]
            if trend:
                ev.append({"by": "data", "date_grows_with_number": trend})
            if hint:
                ev.append({"by": "name", "hint": v})
            fact = self._mk_fact(  # type: ignore[attr-defined]
                t.name,
                FactKind.KEY,
                ["version", *sorted(gcols)],
                M("key_version", entity=", ".join(entity), v=v, share=multi_share * 100),
                {"columns": gcols, "unique": True, "entity": entity, "version": v, "multi_share": round(multi_share, 4)},
                FactStatus.ASSUMED,
                ev,
                True,
            )
            out.facts.append(fact)
            self._ask(  # type: ignore[attr-defined]
                "row_versions", f"{t.name}|{','.join(sorted(gcols))}",
                M("q_version", t=self.sn(t.name), entity=", ".join(entity), v=v),  # type: ignore[attr-defined]
                [
                    Opt(pick, M(f"opt_version_{key}"), (edit(fact.id, {"version_pick": pick}, affects=True),),
                        decision=M(f"dec_pick_{key if key != 'meaning' else 'question'}", t=self.sn(t.name)))  # type: ignore[attr-defined]
                    for pick, key in (("last", "last"), ("first", "first"), ("all", "all"), ("by_question", "meaning"))
                ],
                M("aff_version", t=self.sn(t.name)),  # type: ignore[attr-defined]
                M(
                    "why_version",
                    share=multi_share * 100,
                    why=(
                        M("why_version_stable", stable=stable, all=len(others))
                        if stable_ratio >= 0.5
                        else M("why_version_date") if trend else M("why_version_name")
                    ),
                ),
                85,
                (fact.id,),
                t.name,
            )
            return True
        return False

    # --- устойчивость значений от даты к дате (остаток или поток) ------------------------------------------------------

    async def _persistence(self, t: TableSchema, entity: list[str], date_col: str, measure: str) -> dict[str, float] | None:
        """Как значение связано со своим же значением на прошлой дате у той же сущности. Остаток держится (корреляция высока
        или значения совпадают), поток (длительность за день, продажи за день) от даты к дате не связан."""
        prof = self.prof[t.name]  # type: ignore[attr-defined]
        ents = ", ".join(quote_ident(c) for c in entity)
        qm, qd = quote_ident(measure), quote_ident(date_col)
        r = (
            await self.q(  # type: ignore[attr-defined]
                f"select corr(v, pv) as c, avg((v = pv)::int) as eq, count(pv) as pairs from "
                f"(select {qm}::float8 as v, lag({qm}::float8) over (partition by {ents} order by {qd}) as pv from {prof.src}) s "
                f"where pv is not null and v is not null"
            )
        )[0]
        if not r["pairs"] or r["pairs"] < 30:
            return None
        return {"corr": float(r["c"]) if r["c"] is not None else 0.0, "eq": float(r["eq"] or 0), "pairs": float(r["pairs"])}

    # --- несуммируемые величины -----------------------------------------------------------------------------------------

    async def _nonadditive(self, t: TableSchema) -> None:
        """Оценки, температура, доли, цены за единицу: складывать нельзя совсем (``additive: нет``)."""
        prof, out = self.prof[t.name], self.out[t.name]  # type: ignore[attr-defined]
        n = prof.n
        if not n:
            return
        key_cols = self._core_key_cols(t)  # type: ignore[attr-defined]
        fk_cols = {c for f in out.facts if f.kind is FactKind.RELATION for c in f.data["from"]}
        dates = {c.name for c, _ in self._date_columns(t)}  # type: ignore[attr-defined]
        have = {f.id for f in out.facts}
        cands = [
            c for c in t.columns
            if c.family in ("num", "float", "int")
            and c.name not in key_cols and c.name not in fk_cols and c.name not in dates
            and prof.cols[c.name].nn > 0 and (prof.cols[c.name].nd or 0) > 1
            and not (c.family == "int" and prof.cols[c.name].nd == n)
        ]
        reasons: dict[str, list[dict[str, Any]]] = defaultdict(list)
        kinds: dict[str, str] = {}

        def add(col: str, kind: str, ev: dict[str, Any]) -> None:
            reasons[col].append(ev)
            kinds.setdefault(col, kind)

        # 1) доля: все значения от 0 до 1, дробные, разных много (не флаг)
        for c in cands:
            cp = prof.cols[c.name]
            lo, hi = _f(cp.min), _f(cp.max)
            if c.family in ("num", "float") and lo is not None and hi is not None and lo >= 0 and hi <= 1 and (cp.nd or 0) >= 5:
                add(c.name, "доля", {"by": "data", "range": [cp.min, cp.max], "distinct": cp.nd})
        # 2) цена за единицу: цена × количество = сумма почти во всех строках (имена не нужны)
        num = [c for c in cands if c.family in ("num", "float", "int")][:8]
        if len(num) >= 3:
            exprs, combos = [], []
            for a, b in itertools.combinations(num, 2):
                for c in num:
                    if c.name in (a.name, b.name):
                        continue
                    # произведение не меньше множителей по размаху значений (множители положительные)
                    amax, bmax, cmax = (_f(prof.cols[x.name].max) for x in (a, b, c))
                    amin, bmin = _f(prof.cols[a.name].min), _f(prof.cols[b.name].min)
                    if None in (amax, bmax, cmax, amin, bmin) or amin <= 0 or bmin <= 0 or cmax < max(amax, bmax):
                        continue
                    k = len(combos)
                    combos.append((a, b, c))
                    qa, qb, qc = (quote_ident(x.name) for x in (a, b, c))
                    exprs.append(
                        f"count(*) filter (where {qa} is not null and {qb} is not null and {qc} is not null "
                        f"and abs({qa}::float8 * {qb}::float8 - {qc}::float8) <= 0.011 * greatest(abs({qc}::float8), 1)) as p{k}"
                    )
                    exprs.append(f"count(*) filter (where {qa} is not null and {qb} is not null and {qc} is not null) as t{k}")
            if exprs:
                row: dict[str, Any] = {}
                for chunk in _chunks(list(range(len(combos))), 12):
                    sql = ", ".join(e for k in chunk for e in exprs[2 * k : 2 * k + 2])
                    row.update((await self.q(f"select {sql} from {prof.src}"))[0])  # type: ignore[attr-defined]
                for k, (a, b, c) in enumerate(combos):
                    tot = row[f"t{k}"]
                    if tot >= 10 and row[f"p{k}"] / tot >= 0.9:
                        price = _price_factor(a, b, prof)
                        if price is not None:
                            add(price, "цена за единицу", {"by": "data", "product_of": [x.name for x in (a, b) if x.name != price], "equals": c.name, "share": round(row[f"p{k}"] / tot, 3)})
        # 2б) накопленный итог рядом с оборотом: прирост колонки от даты к дате равен другой колонке («с начала года» против «за день»)
        grain_f = next((f for f in out.facts if f.kind is FactKind.GRAIN), None)
        dcol = next((c for c, f in self._date_columns(t) if f in ("date", "timestamp")), None)  # type: ignore[attr-defined]
        if len(num) >= 2 and dcol is not None and grain_f is not None and dcol.name in grain_f.data["columns"] and n >= 10:
            ents = [quote_ident(x) for x in grain_f.data["columns"] if x != dcol.name]
            part = f"partition by {', '.join(ents)} " if ents else ""
            pairs = [(c, m) for c in num for m in num if c.name != m.name]
            lags = ", ".join(f"lag({quote_ident(c.name)}::float8) over ({part}order by {quote_ident(dcol.name)}) as l{i}" for i, c in enumerate(num))
            cols_sql = ", ".join(f"{quote_ident(x.name)}::float8 as v{i}" for i, x in enumerate(num))
            idx = {c.name: i for i, c in enumerate(num)}
            exprs = []
            for k, (c, m) in enumerate(pairs):
                ic, im = idx[c.name], idx[m.name]
                exprs.append(
                    f"count(*) filter (where l{ic} is not null and v{ic} is not null and v{im} is not null "
                    f"and abs((v{ic} - l{ic}) - v{im}) <= 0.001 * greatest(abs(v{im}), 1)) as p{k}, "
                    f"count(*) filter (where l{ic} is not null and v{ic} is not null and v{im} is not null) as t{k}"
                )
            row2: dict[str, Any] = {}
            for chunk in _chunks(list(range(len(pairs))), 12):
                body = ", ".join(exprs[k] for k in chunk)
                row2.update((await self.q(f"select {body} from (select {cols_sql}, {lags} from {prof.src}) s"))[0])  # type: ignore[attr-defined]
            for k, (c, m) in enumerate(pairs):
                if row2[f"t{k}"] >= 10 and row2[f"p{k}"] / row2[f"t{k}"] >= 0.95:
                    add(c.name, "накопленный итог", {"by": "data", "increment_equals": m.name, "share": round(row2[f"p{k}"] / row2[f"t{k}"], 3)})
        for c in cands:
            if CUM_NAME.search(c.name) and c.name not in kinds:
                add(c.name, "накопленный итог", {"by": "name", "hint": c.name})
        # 3) имя или комментарий (усиление) + проверка здравого смысла по данным
        for c in cands:
            cp = prof.cols[c.name]
            lo, hi = _f(cp.min), _f(cp.max)
            label = f"{c.name} {c.comment or ''}"
            if SCORE_NAME.search(label) and lo is not None and hi is not None and hi - lo <= 1000 and (cp.nd or 0) <= 120:
                add(c.name, "оценка", {"by": "name", "hint": c.name if SCORE_NAME.search(c.name) else c.comment})
            elif TEMP_NAME.search(label) and lo is not None and hi is not None and lo > -300 and hi < 3000:
                add(c.name, "температура", {"by": "name", "hint": c.name if TEMP_NAME.search(c.name) else c.comment})
            elif PERCENT_NAME.search(label) and lo is not None and hi is not None and (cp.nd or 0) > 1:
                add(c.name, "доля или процент", {"by": "name", "hint": c.name if PERCENT_NAME.search(c.name) else c.comment, "range": [cp.min, cp.max]})
            elif RATIO_NAME.search(label) and lo is not None and hi is not None and 0 <= lo and hi <= 100 and (cp.nd or 0) > 5:
                add(c.name, "доля или процент", {"by": "name", "hint": c.name if RATIO_NAME.search(c.name) else c.comment, "range": [cp.min, cp.max]})
            elif PRICE_NAME.search(label):
                add(c.name, "цена или ставка", {"by": "name", "hint": c.name if PRICE_NAME.search(c.name) else c.comment})
        for col, evs in reasons.items():
            fid_price = fact_id(t.name, FactKind.MEASURE, [col, "price"])
            fid = fact_id(t.name, FactKind.MEASURE, [col, "nonadditive"])
            if fid in have or fid_price in have or any(f.kind is FactKind.MEASURE and f.data.get("name") == col and f.data.get("additive") in ("нет", "не по времени") for f in out.facts):
                continue
            kind = kinds[col]
            by_data = any(e["by"] == "data" for e in evs)
            out.facts.append(
                self._mk_fact(  # type: ignore[attr-defined]
                    t.name,
                    FactKind.MEASURE,
                    [col, "nonadditive"],
                    M("measure_nonadditive", col=col, kind=kind, note=("" if by_data else M("measure_nonadditive_name"))),
                    {"name": col, "sql": col, "table": t.name, "additive": "нет", "kind": kind},
                    FactStatus.ASSUMED,
                    evs,
                    True,
                )
            )

    # --- неденежные единицы ---------------------------------------------------------------------------------------------

    async def _semantic_units(self, t: TableSchema) -> None:
        """Часы, минуты, проценты, градусы, килограммы: по имени и комментарию, по соседней колонке с единицей,
        по справочнику единиц. Единицу кладём только на величину (дробную или с большим числом значений), а не на номер или код."""
        prof, out = self.prof[t.name], self.out[t.name]  # type: ignore[attr-defined]
        n = prof.n
        if not n:
            return
        key_cols = self._core_key_cols(t)  # type: ignore[attr-defined]
        fk_cols = {c for f in out.facts if f.kind is FactKind.RELATION for c in f.data["from"]}
        dates = {c.name for c, _ in self._date_columns(t)}  # type: ignore[attr-defined]
        has_unit = {f.data.get("column") for f in out.facts if f.kind is FactKind.UNIT}
        coded = {f.data.get("column") for f in out.facts if f.kind is FactKind.CODE}
        def named(c: ColumnSchema) -> bool:
            return (
                any(p.search(c.name) or (c.comment and p.search(c.comment)) for p, _ in UNIT_TOKENS)
                or any(p.search(c.name) for p, _ in MONEY_UNIT_NAME)
                or iso_currency_in_name(c.name) is not None
            )

        measures = [
            c for c in t.columns
            if (
                c.family in ("num", "float")
                or (c.family == "int" and ((prof.cols[c.name].nd or 0) >= 20 or named(c)))  # единица в названии: величина и при малом числе значений
            )
            and c.name not in key_cols and c.name not in fk_cols and c.name not in dates and c.name not in has_unit
            and (c.name not in coded or named(c)) and prof.cols[c.name].nn > 0 and (prof.cols[c.name].nd or 0) > 1
            and not (c.family == "int" and prof.cols[c.name].nd == n)
        ]

        def own_unit(c: ColumnSchema) -> tuple[str, str, str] | None:
            iso = iso_currency_in_name(c.name)
            if iso is not None:
                return iso, "name", c.name
            for pat, unit in MONEY_UNIT_NAME:
                if pat.search(c.name):
                    return unit, "name", c.name
            for pat, unit in UNIT_TOKENS:
                if pat.search(c.name):
                    return unit, "name", c.name
                if c.comment and pat.search(c.comment):
                    return unit, "comment", c.comment
            return None

        done: set[str] = set()
        # 1) имя или комментарий называют единицу
        for m in measures:
            hit = own_unit(m)
            if hit is None or _FRACTION_ONLY.search(m.name):
                continue
            label, where, hint = hit
            done.add(m.name)
            out.facts.append(
                self._mk_fact(  # type: ignore[attr-defined]
                    t.name,
                    FactKind.UNIT,
                    [m.name, "semantic"],
                    M("unit_semantic", col=m.name, label=label, where=M("where_name" if where == "name" else "where_comment")),
                    {"column": m.name, "unit": label},
                    FactStatus.ASSUMED,
                    [{"by": where, "hint": hint}],
                    False,
                )
            )
        # 2) соседняя колонка с единицей: значения колонки — единицы измерения. Какой величине она принадлежит, выбираем по
        # общему корню имени; если корня нет, а свободная величина одна — ей
        for u in t.columns:
            cp = prof.cols[u.name]
            if u.family != "text" or not cp.top or not cp.nd or cp.nd > 30 or self._currency_values(cp):  # type: ignore[attr-defined]
                continue
            vals = [(v, k) for v, k in cp.top if v is not None]
            rows = sum(k for _, k in vals)
            if not rows or len(vals) != cp.nd:
                continue
            if sum(k for v, k in vals if str(v).strip().lower() in UNIT_VOCAB) / rows < 0.9:
                continue
            free = [m for m in measures if m.name not in done and not _MONEY_LIKE.search(m.name)]
            stem = re.sub(r"(^|[_\s(])(unit|units|uom|ед\w*|ei)($|_)", "_", u.name.lower()).strip("_")
            related = [m for m in free if stem and (stem in m.name.lower() or m.name.lower() in stem)]
            qty_like = [m for m in free if _QTY_NAME.search(m.name)]
            targets = related or (free if len(free) == 1 else qty_like if len(qty_like) == 1 else [])
            shown = [str(v) for v, k in vals if k >= 5]
            for m in targets:
                done.add(m.name)
                if len(shown) > 1:
                    self._mixed_units(t, m, u, shown)
                out.facts.append(
                    self._mk_fact(  # type: ignore[attr-defined]
                        t.name,
                        FactKind.UNIT,
                        [m.name, "unit_column"],
                        M("unit_column", col=m.name, unit=u.name, shown=(M("unit_column_shown", values=", ".join(shown)) if shown else "")),
                        {"column": m.name, "unit_column": u.name, "values": shown},
                        FactStatus.ASSUMED,
                        [{"by": "data", "unit_column": u.name, "distinct_units": cp.nd, "rows": n}]
                        + ([{"by": "name", "hint": f"{m.name} / {u.name}"}] if related else []),
                        len(vals) > 1,
                    )
                )
        # 3) справочник единиц: колонка с названием вроде unit_id (или связью) ссылается на небольшую таблицу единиц
        rel_to = {f.data["from"][0]: f.data["to"] for f in out.facts if f.kind is FactKind.RELATION and len(f.data["from"]) == 1}
        for ref in self.unit_dictionaries:  # type: ignore[attr-defined]
            if ref["table"] == t.name:
                continue
            for c in t.columns:
                cp = prof.cols[c.name]
                if c.family != ref["key_family"] or not cp.nd or cp.nd > 60 or c.name in key_cols:
                    continue
                if not (UNIT_COLUMN_NAME.search(c.name) or rel_to.get(c.name) == ref["table"]):
                    continue  # без имени или связи малые числа совпадут с любым справочником
                r = (
                    await self.q(  # type: ignore[attr-defined]
                        f"select count(*) filter (where {quote_ident(c.name)} is not null) as nn, "
                        f"count(*) filter (where {quote_ident(c.name)} in (select {quote_ident(ref['key'])} from {ref['qtable']})) as m "
                        f"from {prof.src}"
                    )
                )[0]
                if not r["nn"] or r["m"] / r["nn"] < 0.99:
                    continue
                free = [m for m in measures if m.name not in done and not _MONEY_LIKE.search(m.name)]
                stem = re.sub(r"(^|[_\s(])(unit|units|uom|ед\w*|ei|id)($|_)", "_", c.name.lower()).strip("_")
                related = [m for m in free if stem and (stem in m.name.lower() or m.name.lower() in stem)]
                for m in related or (free if len(free) == 1 else []):
                    done.add(m.name)
                    out.facts.append(
                        self._mk_fact(  # type: ignore[attr-defined]
                            t.name,
                            FactKind.UNIT,
                            [m.name, "unit_lookup"],
                            M("unit_lookup", col=m.name, unit=c.name, table=self.sn(ref["table"]), label=ref["label"]),  # type: ignore[attr-defined]
                            {"column": m.name, "unit_column": c.name, "unit_lookup": {"table": ref["table"], "key": ref["key"], "label": ref["label"]}},
                            FactStatus.ASSUMED,
                            [{"by": "data", "dictionary": ref["table"], "matched_share": round(r["m"] / r["nn"], 3)}],
                            False,
                        )
                    )

    def _mixed_units(self, t: TableSchema, m: ColumnSchema, u: ColumnSchema, shown: list[str]) -> None:
        """У строк одной величины разные единицы (кг и г, шт и упак): складывать без приведения нельзя совсем. Мера не суммируется,
        человеку вопрос: по каждой единице отдельно, привести к одной или считать как есть."""
        out = self.out[t.name]  # type: ignore[attr-defined]
        unit_fid = fact_id(t.name, FactKind.UNIT, [m.name, "unit_column"])
        fact = self._mk_fact(  # type: ignore[attr-defined]
            t.name, FactKind.MEASURE, [m.name, "mixed_units"],
            M("measure_mixed_units", col=m.name, unit=u.name, values=", ".join(shown)),
            {F.NAME: m.name, F.SQL: m.name, F.TABLE: t.name, F.ADDITIVE: F.ADDITIVE_NO, F.KIND: "разные единицы в строках", F.UNIT_COLUMN: u.name},
            FactStatus.ASSUMED,
            [{"by": "data", "unit_column": u.name, "units": shown}],
            True,
        )
        out.facts.append(fact)
        self._ask(  # type: ignore[attr-defined]
            "mixed_units", f"{t.name}.{m.name}",
            M("q_units_mixed", t=self.sn(t.name), col=m.name, unit=u.name, values=", ".join(shown)),  # type: ignore[attr-defined]
            [
                Opt("separate", M("opt_units_separate"), (edit(unit_fid, {F.UNIT_POLICY: "separate"}),), decision=M("dec_units_separate", col=m.name, unit=u.name)),
                Opt("convert", M("opt_units_convert"), (edit(unit_fid, {F.UNIT_POLICY: "convert"}),), decision=M("dec_units_convert", col=m.name, unit=u.name)),
                Opt("as_is", M("opt_units_as_is"), (edit(unit_fid, {F.UNIT_POLICY: "as_is"}), reject(fact.id)),
                    decision=M("dec_units_as_is", col=m.name, unit=u.name)),
            ],
            M("aff_units_mixed", col=m.name),
            M("why_units_mixed", unit=u.name),
            92,
            (fact.id, unit_fid),
            t.name,
        )

    async def _find_unit_dictionaries(self) -> None:
        """Небольшие таблицы, где текстовая колонка — названия единиц (час, минута, кг …), а рядом ключ."""
        self.unit_dictionaries = []  # type: ignore[attr-defined]
        from analyst.knowledge.model import quote_table

        for t in self.schema.values():  # type: ignore[attr-defined]
            prof = self.prof.get(t.name)  # type: ignore[attr-defined]
            if prof is None or not 2 <= prof.n <= 60 or prof.sample:
                continue
            keys = [k for k in self.keys.get(t.name, []) if len(k.columns) == 1 and k.verified]  # type: ignore[attr-defined]
            if not keys:
                continue
            kcol = keys[0].columns[0]
            for c in t.columns:
                if c.family != "text" or c.name == kcol:
                    continue
                r = (
                    await self.q(f"select {quote_ident(c.name)}::text as v from {quote_table(t.name)}")  # type: ignore[attr-defined]
                )
                vals = [str(x["v"]).strip().lower() for x in r if x["v"] is not None]
                if vals and sum(1 for v in vals if v in UNIT_VOCAB or v in UNIT_WORDS) / len(vals) >= 0.8:
                    self.unit_dictionaries.append(  # type: ignore[attr-defined]
                        {"table": t.name, "qtable": quote_table(t.name), "key": kcol, "key_family": t.col(kcol).family, "label": c.name}
                    )
                    break


MIN_ROWS_PLACEHOLDER = 5
CUM_NAME = re.compile(r"(^|[_\s])(cum|cumul\w*|running|accum\w*|ytd|mtd)($|[_\s\d])|накоп|нараст", re.I)
PERCENT_NAME = re.compile(r"%|процент|(^|[_\s(,/])(pct|percent\w*|prc)($|[_\s)\d.,;:])", re.I)  # процент назван прямо: складывать нельзя при любом размахе
_QTY_NAME = re.compile(r"qty|quantity|quant|колич|кол-во|объ[её]м|вес|weight|amount_?kg", re.I)
_MONEY_LIKE = re.compile(r"amount|sum|summ|total|cost|price|cena|revenue|сумм|цена|стоим|выруч|(^|[_\s(])tiyn|копе|cent", re.I)
_FRACTION_ONLY = re.compile(r"tiyn|tyin|копе|cent", re.I)


def _f(v: str | None) -> float | None:
    try:
        return float(v) if v is not None else None
    except ValueError:
        return None


def _chunks(seq: list[Any], size: int):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _price_factor(a: ColumnSchema, b: ColumnSchema, prof: Any) -> str | None:
    """Какой из двух множителей цена: тот, что дробный, когда другой целый; иначе не решаем."""
    def integral(c: ColumnSchema) -> bool:
        cp = prof.cols[c.name]
        return c.family == "int" or (c.scale == 0 if c.scale is not None else False)

    if integral(a) and not integral(b):
        return b.name
    if integral(b) and not integral(a):
        return a.name
    return None
