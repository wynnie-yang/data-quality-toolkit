"""Known-answer fixtures covering the normal import, inspect and export pipeline."""
import csv
from io import BytesIO, StringIO

import pandas as pd
import pytest
from openpyxl import Workbook

from src.checks import Rule, clean_copy, csv_bytes, inspect, report_html
from src.ingest import InputError, load_table


def test_known_answer_flags_and_report_totals():
    payload = """account,site,amount,event_date,approved
001,A,1,2024-02-29,yes
002,B,2,2024-02-29,yes
003,C,3,2024-02-29,no
004,D,4,2024-02-29,yes
005,E,5,2024-02-29,yes
006,F,6,2024-02-29,yes
007,G,7,2024-02-29,no
008,H,80,2024-02-30,maybe
008,H,80,2024-02-30,maybe
 008 ,H,wrong,29/02/2024,yes
009, , ,2024-02-29,yes
""".encode()
    frame = load_table("audit.csv", payload)
    profile, issues = inspect(frame, [Rule("approved", "Allowed values", "yes|no"),
                                     Rule("amount", "Number range", "0:20")], ["account", "site"])
    actual = {(r.record, r.field, r.check, r.severity) for r in issues.itertuples()}
    expected = {(11, "site", "Missing value", "Review"),
                (11, "amount", "Missing value", "Review"),
                (11, "account + site", "Incomplete key", "Violation"),
                (10, "event_date", "Date format", "Review"),
                (10, "amount", "Numeric format", "Review")}
    expected.update((i, "account + site", "Duplicate key", "Violation") for i in [8, 9, 10])
    expected.update((i, "amount", "Number range", "Violation") for i in [8, 9, 10])
    for i in [8, 9]:
        expected.update({(i, "(record)", "Exact duplicate", "Review"),
                         (i, "event_date", "Date format", "Review"),
                         (i, "amount", "IQR outlier", "Review"),
                         (i, "approved", "Allowed values", "Violation")})
    assert actual == expected
    assert len(issues) == len(expected) == 19
    assert profile.set_index("Field").loc["account", "Inferred type"] == "Text (leading-zero codes)"
    csv_rows = list(csv.DictReader(StringIO(csv_bytes(issues).decode("utf-8-sig"))))
    assert len(csv_rows) == 19
    assert "11 records · 5 fields · 19 findings" in report_html(profile, issues, 11).decode()


def test_cleaning_after_trim_uses_source_positions_and_escapes_spreadsheet():
    frame = load_table("audit.csv", 'id,＋header\n001," \u200b＝1+1"\n001,"\u200b＝1+1"\n002,-12\n'.encode())
    before = frame.copy(deep=True)
    cleaned, changes = clean_copy(frame, trim=True, drop_duplicates=True)
    pd.testing.assert_frame_equal(frame, before)
    assert changes.values.tolist() == [[1, "＋header", "Trim whitespace", " \u200b＝1+1", "\u200b＝1+1"],
                                       [2, "(record)", "Drop exact duplicate", "", ""]]
    records = list(csv.reader(StringIO(csv_bytes(cleaned).decode("utf-8-sig"))))
    assert records == [["id", "'＋header"], ["001", "'\u200b＝1+1"], ["002", "-12"]]


def test_excel_uncached_formula_and_sparse_width_limit(monkeypatch):
    book = Workbook()
    sheet = book.active
    sheet.append(["ID", "value", "state"])
    sheet.append(["0002", "=1+1", "ready"])
    out = BytesIO()
    book.save(out)
    assert load_table("audit.xlsx", out.getvalue()).values.tolist() == [["0002", "", "ready"]]
    sheet.cell(2, 151).value = "outside limit"
    out = BytesIO()
    book.save(out)
    from src import ingest

    def unexpected_workbook(_payload):
        pytest.fail("Sparse size should be rejected before the workbook engine runs")

    monkeypatch.setattr(ingest, "_open_workbook", unexpected_workbook)
    with pytest.raises(InputError, match="150 columns"):
        load_table("audit.xlsx", out.getvalue())


def test_large_csv_import_limit_and_utf16_multiline():
    table = load_table("audit.csv", 'id\tlabel\r\n"004"\t"Åland\r\nLän"\r\n'.encode("utf-16"),
                       encoding="utf-16", delimiter="\t")
    assert table.values.tolist() == [["004", "Åland\r\nLän"]]
    near_limit = b"id,status\n" + b"001,ok\n" * 100_000
    assert len(load_table("audit.csv", near_limit)) == 100_000
    with pytest.raises(InputError, match="100,000 data rows"):
        load_table("audit.csv", near_limit + b"002,ok\n")
    with pytest.raises(InputError, match="NUL"):
        load_table("audit.csv", b"id,value\n01,\x00\n")


def test_report_escapes_headers_and_bounded_findings(monkeypatch):
    from src import checks

    frame = load_table("audit.csv", b"id,<b>test</b>\n1, \n1, \n")
    profile, issues = inspect(frame, [], [])
    assert "&lt;b&gt;test&lt;/b&gt;" in report_html(profile, issues, len(frame)).decode()
    monkeypatch.setattr(checks, "MAX_FINDINGS", 3)
    with pytest.raises(ValueError, match="exceeded 3 findings"):
        inspect(frame, [], [])
