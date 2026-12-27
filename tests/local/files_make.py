"""Наборы «трудных файлов» для тестов чтения: создаются на лету во временной папке (в репозитории файлов нет)."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path


def csv_hard(d: Path) -> dict[str, Path]:
    out: dict[str, Path] = {}
    rows = [f"{i:05d};{(i % 28) + 1:02d}.0{(i % 9) + 1}.2024;{1000 + i},{i % 100:02d};Регион {i % 4}" for i in range(1, 501)]
    head = "Код;Дата;Сумма;Регион\n"
    (d / "cp1251.csv").write_bytes((head + "\n".join(rows) + "\nИтого;;999,00;\n").encode("cp1251"))
    out["cp1251"] = d / "cp1251.csv"
    (d / "utf16.csv").write_bytes(("\ufeff" + head + "\n".join(rows)).encode("utf-16"))
    out["utf16"] = d / "utf16.csv"
    (d / "utf8bom.csv").write_bytes(("\ufeff" + head + "\n".join(rows)).encode("utf-8"))
    out["utf8bom"] = d / "utf8bom.csv"
    (d / "comma.csv").write_text("id,amount,d\n" + "\n".join(f"{i},{i}.25,2024-01-{(i % 28) + 1:02d}" for i in range(1, 300)) + "\n", encoding="utf-8")
    out["comma"] = d / "comma.csv"
    (d / "tab.csv").write_text("a\tb\tc\n" + "\n".join(f"{i}\tx{i}\t{i * 2}" for i in range(200)) + "\n", encoding="utf-8")
    out["tab"] = d / "tab.csv"
    # типы по всему файлу: первые 30 000 строк числа, дальше текст в той же колонке
    body = "\n".join(f"{i},{i}" for i in range(30000)) + "\n30000,не число\n"
    (d / "late_text.csv").write_text("n,v\n" + body, encoding="utf-8")
    out["late_text"] = d / "late_text.csv"
    # порядок дня и месяца: все значения двусмысленны
    (d / "ambig.csv").write_text("d,x\n" + "\n".join(f"{(i % 12) + 1:02d}/{((i * 5) % 12) + 1:02d}/2024,{i}" for i in range(60)) + "\n", encoding="utf-8")
    out["ambig"] = d / "ambig.csv"
    # ошибочные строки: лишние колонки, незакрытые кавычки, плохие числа
    (d / "bad.csv").write_text('a,b,c\n1,2,3\n4,5,6,7,8\n9,10,11\n12,13,14\n' + "\n".join(f"{i},{i},{i}" for i in range(15, 300)) + "\n", encoding="utf-8")
    out["bad"] = d / "bad.csv"
    (d / "unclosed.csv").write_text('a,b\n1,2\n"3,4\n5,6\n7,8\n', encoding="utf-8")
    out["unclosed"] = d / "unclosed.csv"
    (d / "bad_numbers.csv").write_text("id,amount\n" + "\n".join(f"{i},{i}.50" for i in range(1, 400)) + "\n400,abc\n401,12.5\n", encoding="utf-8")
    out["bad_numbers"] = d / "bad_numbers.csv"
    (d / "empty.csv").write_text("", encoding="utf-8")
    out["empty"] = d / "empty.csv"
    (d / "multiline.csv").write_text('id,note\n1,"строка\nвторая строка"\n2,"a;b,c"\n3,"с ""кавычками"""\n', encoding="utf-8")
    out["multiline"] = d / "multiline.csv"
    (d / "leading_zero_code.csv").write_text("ИИН,сумма\n" + "\n".join(f"{i:012d},{i}" for i in range(1, 100)) + "\n", encoding="utf-8")
    out["iin"] = d / "leading_zero_code.csv"
    (d / "totals_ru.csv").write_text("Регион;Сумма\nА;10\nБ;20\nИтого;30\nВсего;30\n", encoding="utf-8")
    out["totals"] = d / "totals_ru.csv"
    (d / "legacy.xls").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)
    out["xls"] = d / "legacy.xls"
    return out


def xlsx_hard(d: Path) -> dict[str, Path]:
    import datetime as dt

    import openpyxl

    out: dict[str, Path] = {}
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Продажи"
    ws.append(["Отчёт о продажах", None, None, None])
    ws.append(["Регион", "Период", None, "Код"])
    ws.append([None, "Сумма", "Количество", None])
    ws.merge_cells("B2:C2")
    ws.merge_cells("A2:A3")
    for i in range(1, 51):
        ws.append([f"Город {i % 5}", 100.5 + i, i, f"{i:05d}"])
    ws.append(["Итого", 12345.5, 1275, None])
    ws["B60"] = "=SUM(B4:B53)"
    ws.row_dimensions[10].hidden = True
    ws.column_dimensions["C"].hidden = True
    wb.create_sheet("Скрытый").sheet_state = "hidden"
    ws2 = wb.create_sheet("Даты")
    ws2.append(["d", "t"])
    for i in range(1, 30):
        ws2.append([dt.datetime(2024, 1, i), dt.datetime(2024, 1, i, 13, 30)])
    ws3 = wb.create_sheet("Нули")
    ws3.append(["number"])
    for i in range(1, 20):
        ws3.append([i])
        ws3.cell(i + 1, 1).number_format = "00000"
    wb.save(d / "hard.xlsx")
    out["hard"] = d / "hard.xlsx"
    # формула без сохранённого значения (openpyxl не вычисляет формулы)
    wb2 = openpyxl.Workbook()
    wb2.active.append(["a", "b"])
    for i in range(1, 20):
        wb2.active.append([i, f"=A{i + 1}*2"])
    wb2.save(d / "formulas.xlsx")
    out["formulas"] = d / "formulas.xlsx"
    # бомба сжатия: одна часть сильно сжимается
    with zipfile.ZipFile(d / "bomb.xlsx", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr("xl/worksheets/sheet1.xml", b"0" * (300 * 1024 * 1024))
    out["bomb"] = d / "bomb.xlsx"
    # сущности XML
    with zipfile.ZipFile(d / "entities.xlsx", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]><Types>&b;</Types>')
    out["entities"] = d / "entities.xlsx"
    (d / "notzip.xlsx").write_bytes(b"PK\x03\x04" + b"garbage" * 100)
    out["notzip"] = d / "notzip.xlsx"
    return out


def number_files(d: Path) -> dict[str, Path]:
    """Файлы, где молчаливое чтение дало бы ошибку в 1000 раз или потерю строки (трудные файлы службы)."""
    out: dict[str, Path] = {}

    def w(name: str, text: str, enc: str = "utf-8") -> Path:
        p = d / name
        p.write_bytes(text.encode(enc))
        out[name.rsplit(".", 1)[0]] = p
        return p

    w("thousands_comma.csv", 'id;amount\n' + "\n".join(f'{i};"{i},{100 + i}"' for i in range(1, 60)) + "\n")  # «1,101» ... ровно три цифры
    w("thousands_dot.csv", "id;amount\n" + "\n".join(f"{i};{i}.{100 + i}" for i in range(1, 60)) + "\n")
    w("comma_delim_three.csv", 'id,amount\n' + "\n".join(f'{i},"{i},{100 + i}"' for i in range(1, 60)) + "\n")
    w("decimal_clear.csv", "id;amount\n1;0,125\n2;1,5\n3;2,250\n4;10,5\n")  # впереди ноль и разное число цифр
    w("twice.csv", 'id;amount\n1;"1,234,567"\n2;"2,000,000"\n')  # знак дважды: тысячи
    w("noheader.csv", "1;10\n2;20\n3;30\n4;40\n")
    w("ru_style.csv", "id;amount\n1;1.234,50\n2;12,75\n3;1.000.000,00\n")
    w("en_style.csv", 'id;amount\n1;"1,234.50"\n2;12.75\n3;"1,000,000.00"\n')
    w("marks.csv", "id;amount\n" + "\n".join(f"{i};{i * 10},5" for i in range(1, 30)) + "\n30;-\n31;n/a\n32;NULL\n33;-\n")
    w("parens.csv", "id;amount\n1;(1 234,50)\n2;500,25\n3;(10,10)\n4;7,75\n")
    w("percent.csv", "id;share\n1;12%\n2;7,5%\n3;100%\n")
    w("dates_mixed.csv", "id;d\n1;13/02/2024\n2;02/14/2024\n3;20/03/2024\n4;03/25/2024\n5;27/04/2024\n6;04/28/2024\n")
    w("dates_ambiguous.csv", "id;d\n" + "\n".join(f"{i};{(i % 12) + 1:02d}/{((i * 5) % 12) + 1:02d}/2024" for i in range(40)) + "\n")
    return out
