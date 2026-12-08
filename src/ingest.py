"""Read tabular files without inferring away IDs or literal missing-value labels."""

import csv
import io
import posixpath
import re
import zipfile
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree

import pandas as pd
from python_calamine import CalamineWorkbook

MAX_BYTES = 20 * 1024**2
MAX_EXPANDED_BYTES = 100 * 1024**2
MAX_ROWS = 100_000
MAX_COLUMNS = 150
MAX_CELLS = 500_000


class InputError(ValueError):
    """An input problem that can be shown to an analyst."""


def _check_file(name: str, payload: bytes) -> str:
    extension = Path(name).suffix.lower()
    if extension not in {".csv", ".xlsx", ".xls"}:
        raise InputError("Choose a CSV, XLSX or XLS file.")
    if not payload:
        raise InputError("The file is empty.")
    if len(payload) > MAX_BYTES:
        raise InputError("The file exceeds the 20 MiB upload limit.")
    if extension == ".xlsx":
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                if sum(member.file_size for member in archive.infolist()) > MAX_EXPANDED_BYTES:
                    raise InputError("The workbook exceeds the 100 MiB expanded size limit.")
        except zipfile.BadZipFile as exc:
            raise InputError("The XLSX file is corrupt or uses a different format.") from exc
    return extension


def _read_csv(payload: bytes, encoding: str, delimiter: str | None) -> list:
    try:
        text = payload.decode(encoding)
    except (UnicodeDecodeError, LookupError) as exc:
        raise InputError("The file could not be decoded. Select its source encoding.") from exc
    if not text.strip():
        raise InputError("The file has no records.")
    if "\x00" in text:
        raise InputError("The CSV contains NUL characters. Check the encoding or export it again.")
    if delimiter is None:
        try:
            delimiter = csv.Sniffer().sniff(text[:16384], delimiters=",;\t|").delimiter
        except csv.Error:
            delimiter = ","
    with io.StringIO(text, newline="") as stream:
        reader = csv.reader(stream, delimiter=delimiter, strict=True)
        try:
            header = next(reader, [])
            if len(header) > MAX_COLUMNS:
                raise InputError(f"Limit the dataset to {MAX_COLUMNS:,} columns.")
            records = [header]
            for row in reader:
                if len(row) != len(header):
                    raise InputError(f"CSV line {reader.line_num} has {len(row)} fields. Expected {len(header)}.")
                if len(records) > MAX_ROWS:
                    raise InputError(f"Limit the dataset to {MAX_ROWS:,} data rows.")
                if len(records) * len(header) > MAX_CELLS:
                    raise InputError(f"Limit the dataset to {MAX_CELLS:,} cells.")
                records.append(row)
        except csv.Error as exc:
            raise InputError(f"Malformed CSV near line {reader.line_num}.") from exc
    return records


def _check_xlsx_sheet(payload: bytes, sheet: str | int) -> None:
    """Check actual cell coordinates before the workbook engine expands sparse ranges."""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        sheets = workbook.findall(".//{*}sheet")
        selected = next(item for item in sheets if item.get("name") == sheet) if isinstance(sheet, str) else sheets[sheet]
        relationship = next(value for key, value in selected.attrib.items() if key.endswith("}id"))
        relations = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        target = next(item.attrib["Target"] for item in relations if item.get("Id") == relationship)
        part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
        last_row, last_column = 0, 0
        with archive.open(part) as xml:
            for _, element in ElementTree.iterparse(xml, events=("end",)):
                if element.tag.endswith("}c"):
                    data_rows, columns = _cell_coordinates(element)
                    last_row = max(last_row, data_rows)
                    last_column = max(last_column, columns)
                    _check_sheet_dimensions(last_row, last_column)
                    element.clear()
                elif element.tag.endswith("}row"):
                    element.clear()


def _cell_coordinates(element: ElementTree.Element) -> tuple[int, int]:
    if not any(child.tag.rsplit("}", 1)[-1] in {"v", "is", "f"} for child in element):
        return 0, 0
    address = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", element.get("r", ""))
    if address is None:
        raise InputError("The worksheet contains a cell without a supported address.")
    column = 0
    for letter in address[1]:
        column = column * 26 + ord(letter) - ord("A") + 1
    return int(address[2]) - 1, column


def _check_sheet_dimensions(data_rows: int, columns: int) -> None:
    if data_rows > MAX_ROWS or columns > MAX_COLUMNS:
        raise InputError(f"Limit the dataset to {MAX_ROWS:,} rows and {MAX_COLUMNS:,} columns.")
    if data_rows * columns > MAX_CELLS:
        raise InputError(f"Limit the dataset to {MAX_CELLS:,} cells.")


def _open_workbook(payload: bytes):
    return CalamineWorkbook.from_filelike(io.BytesIO(payload))


def sheet_names(name: str, payload: bytes) -> list[str]:
    extension = _check_file(name, payload)
    if extension == ".csv":
        return []
    try:
        with _open_workbook(payload) as workbook:
            return workbook.sheet_names
    except Exception as exc:
        raise InputError("The workbook could not be opened. Check its format or encryption.") from exc


def _excel_text(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if type(value) is date:
        return datetime.combine(value, datetime.min.time()).isoformat(sep=" ")
    return str(value)


def load_table(name: str, payload: bytes, *, encoding="utf-8-sig", delimiter=None, sheet=0) -> pd.DataFrame:
    extension = _check_file(name, payload)
    if extension == ".csv":
        records = _read_csv(payload, encoding, delimiter)
    else:
        try:
            if extension == ".xlsx":
                _check_xlsx_sheet(payload, sheet)
            with _open_workbook(payload) as workbook:
                selected = (workbook.get_sheet_by_name(sheet) if isinstance(sheet, str)
                            else workbook.get_sheet_by_index(sheet))
                if selected.end is None:
                    raise InputError("Provide a header row and at least one data row.")
                last_row, last_column = selected.end
                _check_sheet_dimensions(last_row, last_column + 1)
                records = [[_excel_text(cell) for cell in row] for row in selected.to_python(skip_empty_area=False)]
        except InputError:
            raise
        except Exception as exc:
            raise InputError("The selected worksheet could not be read.") from exc
    if len(records) < 2:
        raise InputError("Provide a header row and at least one data row.")
    header, *rows = records
    header = [str(column).strip() for column in header]
    if not header or any(not column for column in header):
        raise InputError("Every column needs a header.")
    if len(set(header)) != len(header):
        raise InputError("Column headers must be unique after trimming.")
    if len(header) > MAX_COLUMNS or len(rows) > MAX_ROWS:
        raise InputError(f"Limit the dataset to {MAX_ROWS:,} rows and {MAX_COLUMNS:,} columns.")
    if len(rows) * len(header) > MAX_CELLS:
        raise InputError(f"Limit the dataset to {MAX_CELLS:,} cells.")
    return pd.DataFrame(rows, columns=header, dtype="string")
