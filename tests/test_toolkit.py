from io import BytesIO

import pandas as pd
import pytest

from src.checks import Rule, clean_copy, csv_bytes, inspect, report_html
from src.ingest import InputError, load_table, sheet_names


def test_csv_preserves_identifiers_literals_and_encodings():
    payload = "id;value\n0001;NA\n0002;Åland\n".encode("cp1252")
    with pytest.raises(InputError, match="decoded"):
        load_table("sample.csv", payload)
    result = load_table("sample.csv", payload, encoding="cp1252")
    assert result.values.tolist() == [["0001", "NA"], ["0002", "Åland"]]


@pytest.mark.parametrize("filename,payload,message", [
    ("data.csv", b"", "empty"),
    ("data.csv", b"x,y\n", "at least one"),
    ("data.csv", b"x,x\n1,2", "unique"),
    ("data.csv", b"x,y\n1,2\n3", "fields"),
    ("data.csv", b"x\n\"unfinished", "Malformed"),
    ("data.xlsx", b"not a workbook", "corrupt"),
    ("data.xls", b"not a workbook", "worksheet"),
    ("data.pdf", b"example", "Choose"),
])
def test_bad_files(filename, payload, message):
    with pytest.raises(InputError, match=message):
        load_table(filename, payload)


def test_select_excel_sheet_and_keep_text_id():
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        pd.DataFrame({"ID": ["001"], "age": [3]}).to_excel(writer, sheet_name="Records", index=False)
        pd.DataFrame({"Note": ["test"]}).to_excel(writer, sheet_name="Notes", index=False)
    assert sheet_names("data.xlsx", output.getvalue()) == ["Records", "Notes"]
    assert load_table("data.xlsx", output.getvalue(), sheet="Records").values.tolist() == [["001", "3"]]


def test_profile_checks_dates_keys_duplicates_and_custom_rules():
    csv = b"id,date,points\n1,2024-02-29,3\n2,2025-02-29,9\n2,2025-02-29,9\n ,03/02/2025,\n"
    frame = load_table("data.csv", csv)
    profile, issues = inspect(frame, [Rule("points", "Number range", "1:5")], ["id"])
    found = set(issues.itertuples(index=False, name=None))
    assert profile.set_index("Field").loc["date", "Inferred type"] == "Date/time"
    assert {(record, check) for record, _, check, _, _ in found} >= {
        (2, "Exact duplicate"), (2, "Date format"), (2, "Duplicate key"),
        (3, "Number range"), (4, "Missing value"), (4, "Incomplete key"),
    }
    assert not any(row[0] == 1 for row in found)


def test_outlier_is_review_and_non_present_values_skip_optional_rules():
    frame = pd.DataFrame({"x": pd.Series(["1", "2", "3", "4", "5", "6", "7", "100", ""], dtype="string")})
    _, issues = inspect(frame, [Rule("x", "Number range", "0:20")], [])
    assert list(issues.loc[issues.check == "IQR outlier", "severity"]) == ["Review"]
    assert list(issues.loc[issues.check == "Number range", "record"]) == [8]


def test_cleaning_is_ordered_traceable_and_preserves_input():
    frame = load_table("data.csv", b"id,note\n001, ok \n001,ok\n002,keep\n")
    cleaned, changes = clean_copy(frame, trim=True, drop_duplicates=True)
    assert frame.iloc[0, 1] == " ok "
    assert cleaned.values.tolist() == [["001", "ok"], ["002", "keep"]]
    assert changes[["record", "action"]].values.tolist() == [[1, "Trim whitespace"], [2, "Drop exact duplicate"]]


def test_spreadsheet_and_html_export_escapes_user_data():
    frame = pd.DataFrame({"<script>": ["<script>alert(1)</script>", " =2+2", "-15"]}, dtype="string")
    profile, issues = inspect(frame, [], [])
    assert b"<script>" not in report_html(profile, issues, 3)
    assert "' =2+2" in csv_bytes(frame).decode("utf-8-sig")
    assert "'-15" not in csv_bytes(frame).decode("utf-8-sig")
