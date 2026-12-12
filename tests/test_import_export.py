"""CSV / Excel import and export against real files."""
import csv
import datetime as dt

import pytest
from openpyxl import Workbook, load_workbook

from core.dbf_engine import DBFEngine
from services.csv_service import CSVService
from services.excel_service import ExcelService
from services.import_schema import sanitize_field_names
from tests.conftest import read_disk


def write_csv(path, text, encoding="utf-8"):
    path.write_text(text, encoding=encoding)
    return path


def fields_of(path):
    e = DBFEngine(); e.open(str(path))
    f = [(x.name, x.field_type, x.width, x.decimals) for x in e.get_field_definitions()]
    e.close()
    return f


def test_csv_import_real_world_headers_and_types(tmp_path):
    src = write_csv(tmp_path / "orders.csv",
                    "﻿Customer Name,Order Total,Order Date,Paid?,Zip Code,Notes\n"
                    "José,12.5,2024-01-03,yes,00123,\n"
                    "Li,1000,2024-02-04,no,94105,rush order\n", "utf-8")
    out = tmp_path / "orders.dbf"
    ok, msg = CSVService.create_dbf_from_csv(str(src), str(out))
    assert ok, msg
    names = [f[0] for f in fields_of(out)]
    assert names == ["CUSTOMER_N", "ORDER_TOTA", "ORDER_DATE", "PAID", "ZIP_CODE", "NOTES"]
    types = {f[0]: f[1] for f in fields_of(out)}
    assert types == {"CUSTOMER_N": "C", "ORDER_TOTA": "N", "ORDER_DATE": "D",
                     "PAID": "L", "ZIP_CODE": "C", "NOTES": "C"}
    disk = read_disk(out)
    assert disk[0]["CUSTOMER_N"] == "José"            # BOM stripped, accent kept
    assert disk[0]["ORDER_TOTA"] == 12.5 and disk[1]["ORDER_TOTA"] == 1000
    assert disk[0]["ORDER_DATE"] == dt.date(2024, 1, 3)
    assert disk[0]["PAID"] is True and disk[1]["PAID"] is False
    assert disk[0]["ZIP_CODE"] == "00123"             # leading zeros preserved
    assert disk[1]["NOTES"] == "rush order"


def test_csv_import_semicolon_and_duplicate_headers(tmp_path):
    src = write_csv(tmp_path / "s.csv", "Amount;Amount;Description of the item\n1,5;2;a\n", "utf-8")
    ok, msg = CSVService.create_dbf_from_csv(str(src), str(tmp_path / "s.dbf"))
    assert ok, msg
    assert [f[0] for f in fields_of(tmp_path / "s.dbf")] == ["AMOUNT", "AMOUNT_2", "DESCRIPTIO"]
    # '1,5' is not a valid number with '.' decimals -> kept as text, not lost
    assert read_disk(tmp_path / "s.dbf")[0]["AMOUNT"] == "1,5"


def test_csv_import_long_text_becomes_memo(tmp_path):
    long = "y" * 400
    src = write_csv(tmp_path / "m.csv", f"ID,Body\n1,{long}\n")
    out = tmp_path / "m.dbf"
    ok, msg = CSVService.create_dbf_from_csv(str(src), str(out))
    assert ok, msg
    assert dict((f[0], f[1]) for f in fields_of(out))["BODY"] == "M"
    assert read_disk(out)[0]["BODY"] == long
    assert out.with_suffix(".dbt").exists()


def test_csv_import_wrong_encoding_reports_error(tmp_path):
    src = tmp_path / "latin.csv"
    src.write_bytes("Name\nJosé\n".encode("cp1252"))
    ok, msg = CSVService.create_dbf_from_csv(str(src), str(tmp_path / "x.dbf"), encoding="utf-8-sig")
    assert not ok and "encoding" in msg
    assert not (tmp_path / "x.dbf").exists()
    ok, msg = CSVService.create_dbf_from_csv(str(src), str(tmp_path / "x.dbf"), encoding="cp1252")
    assert ok, msg
    assert read_disk(tmp_path / "x.dbf")[0]["NAME"] == "José"


def test_csv_import_never_silently_drops_data(tmp_path):
    src = write_csv(tmp_path / "bad.csv", "A,B\n1,2\n3,4,EXTRA\n")
    out = tmp_path / "bad.dbf"
    ok, msg = CSVService.create_dbf_from_csv(str(src), str(out))
    assert not ok and "Row 3" in msg and "No file was written" in msg
    assert not out.exists()


def test_csv_import_unencodable_text_rejected(tmp_path):
    src = write_csv(tmp_path / "cn.csv", "Name\n中文\n")
    ok, msg = CSVService.create_dbf_from_csv(str(src), str(tmp_path / "cn.dbf"), codepage="cp1252")
    assert not ok and "code page" in msg
    assert not (tmp_path / "cn.dbf").exists()


def test_csv_import_overwrite_replaces_whole_file_set(tmp_path):
    out = tmp_path / "o.dbf"
    a = write_csv(tmp_path / "a.csv", "Body\n" + "z" * 300 + "\n")
    assert CSVService.create_dbf_from_csv(str(a), str(out))[0]
    assert out.with_suffix(".dbt").exists()
    b = write_csv(tmp_path / "b.csv", "X\n1\n2\n")
    assert CSVService.create_dbf_from_csv(str(b), str(out))[0]
    assert len(read_disk(out)) == 2
    assert not out.with_suffix(".dbt").exists()     # stale memo of the old file removed
    assert not list(tmp_path.glob("*__import_tmp*"))


def test_csv_import_then_edit(tmp_path):
    src = write_csv(tmp_path / "e.csv", "Name,Qty\nA,1\n")
    out = tmp_path / "e.dbf"
    assert CSVService.create_dbf_from_csv(str(src), str(out))[0]
    e = DBFEngine(); e.open(str(out))
    assert e.update_field(0, "NAME", "Ten chars!")[0]     # headroom: C width >= 10
    assert e.update_field(0, "QTY", "250")[0]
    e.close()
    assert read_disk(out)[0]["QTY"] == 250


def test_sanitize_field_names():
    names, _ = sanitize_field_names(["", "1st", "a b", "ÄÖÜ", "x" * 15, "x" * 15])
    assert all(len(n) <= 10 and n[0].isalpha() for n in names)
    assert len(set(names)) == len(names)


def test_csv_export_roundtrip(db3_file, tmp_path):
    e = DBFEngine(); e.open(str(db3_file))
    e.delete_record(2)
    out = tmp_path / "out.csv"
    ok, msg = CSVService.export_to_csv(e, str(out))
    e.close()
    assert ok, msg
    rows = list(csv.reader(out.open(encoding="utf-8")))
    assert rows[0] == ["NAME", "AMT", "QTY", "DT", "OK", "NOTE"]
    assert rows[1] == ["Alice", "12.50", "3", "2024-01-02", "T", "first memo"]
    assert len(rows) == 3                     # deleted record excluded


def test_excel_export_and_import(db3_file, tmp_path):
    e = DBFEngine(); e.open(str(db3_file))
    x = tmp_path / "out.xlsx"
    ok, msg = ExcelService.export_to_excel(e, str(x))
    e.close()
    assert ok, msg
    assert load_workbook(x).active["A2"].value == "Alice"

    wb = Workbook(); ws = wb.active
    ws.append(["Item", "Price", "When", "Active"])
    ws.append(["Pen", 1.25, dt.datetime(2024, 3, 4), True])
    ws.append(["Book", 12, dt.datetime(2024, 3, 5), False])
    src = tmp_path / "in.xlsx"; wb.save(src)
    out = tmp_path / "xl.dbf"
    ok, msg = ExcelService.create_dbf_from_excel(str(src), str(out))
    assert ok, msg
    disk = read_disk(out)
    assert disk[0] == {"ITEM": "Pen", "PRICE": 1.25, "WHEN": dt.date(2024, 3, 4), "ACTIVE": True,
                       "_deleted": False}
    assert disk[1]["PRICE"] == 12
