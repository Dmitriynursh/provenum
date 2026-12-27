"""Демонстрационный проект без базы данных: набор файлов с выдуманными данными (прокат велосипедов в вымышленном городе).

Генерируется детерминированно (одно зерно, тот же набор при каждом запуске), весит меньше 2 МБ. Три поучительные особенности:

1. Две даты: в ``rentals.csv`` есть ``booked_on`` (когда оформили) и ``ride_date`` (когда поехали). «Выручка за месяц» зависит от того, какую взять.
2. Дубли: часть поездок записана дважды (повторная выгрузка), у дублей один и тот же ``rental_id``.
3. Разные единицы: ``rentals.csv`` — длительность в минутах и дистанция в километрах, ``repairs.xlsx`` — время работы в часах и пробег в метрах.

Коды станций (``station_code``) начинаются с нулей и должны остаться текстом.
"""

from __future__ import annotations

import csv
import re
import datetime as dt
import random
from pathlib import Path

SEED = 20240601
STATIONS = [("001", "Набережная"), ("002", "Университет"), ("003", "Рынок"), ("004", "Вокзал"), ("005", "Парк"), ("006", "Стадион")]
STATIONS_EN = ["Embankment", "University", "Market", "Station", "Park", "Stadium"]  # те же станции для английского проекта: числа те же
TARIFF_PER_MIN = {"001": 3, "002": 2, "003": 3, "004": 4, "005": 2, "006": 3}  # условных денежных единиц


def make_demo(folder: Path | str, lang: str = "ru") -> list[Path]:
    """Создаёт файлы в ``folder`` и возвращает их пути. Язык меняет только слова (названия станций, листа, заголовков ремонта): числа одни."""
    en = lang == "en"
    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(SEED)
    out: list[Path] = []

    p = d / "stations.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["station_code", "station_name", "docks"])
        for (code, name), name_en in zip(STATIONS, STATIONS_EN, strict=True):
            w.writerow([code, name_en if en else name, rnd.choice([12, 16, 20])])
    out.append(p)

    rows: list[list] = []
    start = dt.date(2024, 4, 1)
    for i in range(1, 2401):
        code = rnd.choice(STATIONS)[0]
        ride = start + dt.timedelta(days=rnd.randrange(0, 120))
        booked = ride - dt.timedelta(days=rnd.choice([0, 0, 0, 1, 2, 5, 12]))  # часть броней сделана в прошлом месяце
        minutes = max(3, int(rnd.gauss(34, 18)))
        km = round(minutes * rnd.uniform(0.15, 0.3), 2)
        rows.append([f"R{i:05d}", code, booked.isoformat(), ride.isoformat(), minutes, km, minutes * TARIFF_PER_MIN[code]])
    for r in rnd.sample(rows, 90):  # дубли: повторная выгрузка тех же поездок
        rows.append(list(r))
    rnd.shuffle(rows)
    p = d / "rentals.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rental_id", "station_code", "booked_on", "ride_date", "duration_min", "distance_km", "amount"])
        w.writerows(rows)
    out.append(p)

    import openpyxl

    wb = openpyxl.Workbook()
    wb.properties.created = wb.properties.modified = dt.datetime(2024, 6, 1)  # одинаковые байты при каждом запуске
    ws = wb.active
    ws.title = "Repairs" if en else "Ремонт"
    ws.append(["Bicycle repair log" if en else "Журнал ремонта велосипедов"])
    ws.append(["Station" if en else "Станция", "Work" if en else "Работы", None, "Mileage" if en else "Пробег"])
    ws.append([None, "Hours" if en else "Часы", "Cost" if en else "Стоимость", "m" if en else "м"])
    ws.merge_cells("B2:C2")
    total_h = total_c = 0.0
    for k in range(40):
        code = rnd.choice(STATIONS)[0]
        hours = round(rnd.uniform(0.5, 6), 1)
        cost = round(hours * rnd.choice([800, 1000, 1200]), 2)
        total_h, total_c = total_h + hours, total_c + cost
        c = ws.cell(4 + k, 1, code)
        c.number_format = "@"
        ws.cell(4 + k, 2, hours)
        ws.cell(4 + k, 3, cost)
        ws.cell(4 + k, 4, rnd.randrange(800, 9000, 10))
    ws.append(["Total" if en else "Итого", round(total_h, 1), round(total_c, 2), None])
    p = d / "repairs.xlsx"
    wb.save(p)
    _fix_zip_times(p)
    out.append(p)
    return out


def _fix_zip_times(p: Path) -> None:
    """В zip у каждой части своя отметка времени записи; выставляем одну, чтобы файл был побайтно одинаковым."""
    import zipfile

    tmp = p.with_suffix(".tmp")
    with zipfile.ZipFile(p) as zi, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zo:
        for info in zi.infolist():
            ni = zipfile.ZipInfo(info.filename, (2024, 6, 1, 0, 0, 0))
            ni.compress_type = zipfile.ZIP_DEFLATED
            data = zi.read(info.filename)
            if info.filename == "docProps/core.xml":  # openpyxl при сохранении ставит текущее время изменения
                data = re.sub(rb"(<dcterms:(created|modified)[^>]*>)[^<]*", rb"\g<1>2024-06-01T00:00:00Z", data)
            zo.writestr(ni, data)
    tmp.replace(p)
