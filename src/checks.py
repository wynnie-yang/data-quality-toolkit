"""Column profiling, transparent quality rules, and non-mutating cleanup."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from io import StringIO

import numpy as np
import pandas as pd

DATE_FORMATS = {
    "ISO date": (r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d"),
    "Day/Month/Year": (r"\d{2}/\d{2}/\d{4}", "%d/%m/%Y"),
    "ISO timestamp": (r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", "%Y-%m-%d %H:%M:%S"),
}
EMAIL = r"[^\s@]+@[^\s@]+\.[^\s@]+"
MAX_RULES = 20
MAX_FINDINGS = 550_000
ISSUE_COLUMNS = ["record", "field", "check", "severity", "detail"]
RULE_TYPES = [
    "Required", "Unique", "Number range", "Allowed values", "ISO date",
    "Day/Month/Year", "ISO timestamp", "Email", "Integer",
]


@dataclass(frozen=True)
class Rule:
    field: str
    check: str
    parameter: str = ""


def missing(values: pd.Series) -> pd.Series:
    return values.isna() | values.str.strip().eq("").fillna(False)


def numbers(values: pd.Series) -> pd.Series:
    return pd.to_numeric(values, errors="coerce").replace([np.inf, -np.inf], np.nan)


def valid_date(values: pd.Series, name: str) -> pd.Series:
    pattern, date_format = DATE_FORMATS[name]

    def valid(value):
        if pd.isna(value) or not re.fullmatch(pattern, value):
            return False
        try:
            datetime.strptime(value, date_format)
            return True
        except ValueError:
            return False

    return values.map(valid)


def infer(values: pd.Series) -> tuple[str, str | None]:
    sample = values.loc[~missing(values)].str.strip()
    if sample.empty:
        return "Empty", None
    if sample.str.casefold().isin(["true", "false"]).all():
        return "Boolean", None
    if sample.str.fullmatch(r"[+-]?\d+").mean() >= 0.8:
        if sample.str.fullmatch(r"0\d+").any():
            return "Text (leading-zero codes)", None
        return "Integer", None
    if numbers(sample).notna().mean() >= 0.8:
        return "Number", None
    shape_counts = {name: sample.str.fullmatch(pattern).sum() for name, (pattern, _) in DATE_FORMATS.items()}
    if sum(shape_counts.values()) / len(sample) >= 0.6:
        return "Date/time", max(shape_counts, key=shape_counts.get)
    if sample.str.fullmatch(EMAIL).mean() >= 0.8:
        return "Email", None
    return "Text", None


def _rule_mask(values: pd.Series, rule: Rule) -> tuple[pd.Series, str]:
    present = ~missing(values)
    clean = values.str.strip()
    if rule.check == "Required":
        return ~present, "A value is required."
    if rule.check == "Unique":
        return present & clean.duplicated(keep=False), "The trimmed key occurs more than once."
    if rule.check == "Number range":
        parts = rule.parameter.split(":")
        try:
            lower, upper = [float(part) for part in parts]
        except ValueError as exc:
            raise ValueError(f"{rule.field}: use min:max for a number range.") from exc
        if not np.isfinite([lower, upper]).all() or lower > upper:
            raise ValueError(f"{rule.field}: use finite bounds in ascending order.")
        return present & ~numbers(clean).between(lower, upper).fillna(False), f"Expected a number from {lower:g} to {upper:g}."
    if rule.check == "Allowed values":
        allowed = {value.strip() for value in rule.parameter.split("|") if value.strip()}
        if not allowed:
            raise ValueError(f"{rule.field}: enter choices separated by |.")
        return present & ~clean.isin(allowed), "Value is outside the configured list."
    if rule.check in DATE_FORMATS:
        return present & ~valid_date(clean, rule.check), f"Expected a valid {rule.check} value."
    if rule.check == "Email":
        return present & ~clean.str.fullmatch(EMAIL, na=False), "Expected an email-like format."
    if rule.check == "Integer":
        return present & ~clean.str.fullmatch(r"[+-]?\d+", na=False), "Expected an integer."
    raise ValueError(f"Unknown rule {rule.check!r}.")


def inspect(frame: pd.DataFrame, rules: list[Rule], keys: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Record positions start at 1 after the header, regardless of pandas index."""
    if len(rules) > MAX_RULES:
        raise ValueError(f"Use up to {MAX_RULES} custom rules per run.")
    issues, profiles = [], []

    def flag(mask, field, check, severity, detail):
        records = np.flatnonzero(mask.fillna(False).to_numpy(dtype=bool)) + 1
        if len(issues) + len(records) > MAX_FINDINGS:
            raise ValueError(f"Checks exceeded {MAX_FINDINGS:,} findings. Split the dataset or reduce overlapping rules.")
        issues.extend((record, field, check, severity, detail) for record in records)

    flag(frame.duplicated(keep=False), "(record)", "Exact duplicate", "Review", "Identical values occur on another record.")
    for field in frame:
        values = frame[field]
        empty = missing(values)
        clean = values.str.strip()
        kind, date_format = infer(values)
        profiles.append((field, kind, int(empty.sum()), int(clean[~empty].nunique()), date_format or ""))
        flag(empty, field, "Missing value", "Review", "Empty or whitespace-only cell.")
        if kind == "Date/time":
            flag(~empty & ~valid_date(clean, date_format), field, "Date format", "Review",
                 f"Expected the predominant format ({date_format}) and a valid calendar date.")
        if kind == "Email":
            flag(~empty & ~clean.str.fullmatch(EMAIL, na=False), field, "Email format", "Review", "Email-like field contains an unexpected format.")
        if kind in {"Integer", "Number"}:
            numeric = numbers(clean)
            format_ok = clean.str.fullmatch(r"[+-]?\d+", na=False) if kind == "Integer" else numeric.notna()
            flag(~empty & ~format_ok, field, "Numeric format", "Review", "Value differs from the inferred numeric format.")
            if numeric.notna().sum() >= 8:
                q1, q3 = numeric.quantile([0.25, 0.75])
                spread = q3 - q1
                if spread > 0:
                    outlier = (numeric < q1 - 1.5 * spread) | (numeric > q3 + 1.5 * spread)
                    flag(outlier, field, "IQR outlier", "Review", "Outside 1.5 × IQR fences. Inspect its context before acting.")
    for key in keys:
        if key not in frame:
            raise ValueError(f"Unknown key column {key!r}.")
    if keys:
        trimmed = frame[keys].apply(lambda series: series.str.strip())
        incomplete = pd.concat([missing(trimmed[field]) for field in keys], axis=1).any(axis=1)
        key_label = " + ".join(keys)
        flag(incomplete, key_label, "Incomplete key", "Violation", "At least one key field is empty.")
        collisions = trimmed.loc[~incomplete].duplicated(keep=False).reindex(frame.index, fill_value=False)
        flag(collisions, key_label, "Duplicate key", "Violation", "The complete trimmed key is repeated.")
    for rule in rules:
        if rule.field not in frame:
            raise ValueError(f"Unknown rule column {rule.field!r}.")
        mask, detail = _rule_mask(frame[rule.field], rule)
        flag(mask, rule.field, rule.check, "Violation", detail)
    return (
        pd.DataFrame(profiles, columns=["Field", "Inferred type", "Missing", "Distinct present", "Date format"]),
        pd.DataFrame(issues, columns=ISSUE_COLUMNS).sort_values(["record", "field", "check"], ignore_index=True),
    )


def clean_copy(frame: pd.DataFrame, *, trim: bool, drop_duplicates: bool) -> tuple[pd.DataFrame, pd.DataFrame]:
    result = frame.copy().reset_index(drop=True)
    changes = []
    if trim:
        for field in result:
            stripped = result[field].str.strip()
            changed = result[field].ne(stripped).fillna(False)
            for record in np.flatnonzero(changed.to_numpy(dtype=bool)):
                changes.append((record + 1, field, "Trim whitespace", result.at[record, field], stripped.at[record]))
            result[field] = stripped
    if drop_duplicates:
        removed = result.duplicated(keep="first")
        for record in np.flatnonzero(removed.to_numpy(dtype=bool)):
            changes.append((record + 1, "(record)", "Drop exact duplicate", "", ""))
        result = result.loc[~removed].reset_index(drop=True)
    return result, pd.DataFrame(changes, columns=["record", "field", "action", "before", "after"])


def csv_bytes(frame: pd.DataFrame) -> bytes:
    """Prefix formula-like strings in CSV cells and headers for spreadsheet imports."""
    def quote_formula(value):
        if not isinstance(value, str) or not value:
            return value
        if re.fullmatch(r"[+-][0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value):
            return value
        normalized = unicodedata.normalize("NFKC", value)
        first = next((char for char in normalized
                      if not char.isspace() and unicodedata.category(char) not in {"Cc", "Cf"}), "")
        if first in {"=", "+", "-", "@"} or value.startswith(("\t", "\r", "\n")):
            return "'" + value
        return value

    safe = frame.map(quote_formula).rename(columns=quote_formula)
    return safe.to_csv(index=False).encode("utf-8-sig")


def report_html(profile: pd.DataFrame, issues: pd.DataFrame, rows: int) -> bytes:
    output = StringIO()
    output.write('<!doctype html><html lang="en"><meta charset="utf-8"><title>Data quality report</title>')
    output.write('<style>body{font:16px system-ui;margin:2rem;color:#172c35}th,td{padding:7px;text-align:left;border-bottom:1px solid #ddd}table{border-collapse:collapse;overflow-wrap:anywhere}body{overflow-x:auto}</style>')
    output.write(f"<h1>Data quality report</h1><p>{rows:,} records · {len(profile):,} fields · {len(issues):,} findings</p>")
    output.write("<p>Record numbering starts at one after the header. Each record can have several findings. Review findings need analyst judgment.</p>")
    output.write("<h2>Field profile</h2>" + profile.to_html(index=False, border=0))
    output.write("<h2>Finding counts</h2>")
    counts = issues.groupby(["severity", "check"], sort=True).size().rename("Count").reset_index()
    output.write(counts.to_html(index=False, border=0))
    output.write("<h2>Finding details</h2>")
    if len(issues) > 5000:
        output.write("<p>Showing the first 5,000 findings. Download the findings CSV for all results.</p>")
    output.write(issues.head(5000).to_html(index=False, border=0))
    output.write("<p>Wynnie Yang</p></html>")
    return output.getvalue().encode("utf-8")
