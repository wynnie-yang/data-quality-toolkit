"""Interactive front end for the data quality toolkit."""

import os
import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.checks import MAX_RULES, RULE_TYPES, Rule, clean_copy, csv_bytes, inspect, report_html
from src.ingest import InputError, load_table, sheet_names

SAMPLES = {
    "Customer records": ("customers.csv", ["customer_id"], [("country", "Allowed values", "SE|DK|NO|FI")]),
    "Survey responses": ("surveys.csv", ["response_id"],
                         [("satisfaction", "Number range", "1:5"), ("consent", "Allowed values", "Yes|No")]),
    "Transaction records": ("transactions.csv", ["transaction_id"],
                            [("amount", "Required", ""), ("currency", "Allowed values", "SEK")]),
}
RULE_COLUMNS = ["Field", "Check", "Parameter"]
EVIDENCE_LIMIT = 5000

st.set_page_config(page_title="Automated Data Quality Toolkit", layout="wide")
st.markdown(
    """
    <style>
    .block-container { max-width: 1330px; padding-top: 4.3rem; }
    .tool-hero { padding: clamp(1.35rem, 3.2vw, 2.45rem); background: #e8f3ed;
      border: 1px solid #d5e7db; border-radius: 12px; margin-bottom: .95rem; }
    .tool-hero h1 { font-size: clamp(1.75rem, 4vw, 3rem); color: #102e33;
      letter-spacing: -.045em; padding: 0 0 .35rem; line-height: 1.15; }
    .tool-hero p { color: #34594f; margin: 0; font-size: 1.05rem; }
    [data-testid="stMetric"] { border: 1px solid #dce8e2; padding: .65rem .8rem; border-radius: 8px; }
    [data-testid="stAppDeployButton"] { display: none; }
    @media (max-width: 700px) {
      [data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] [data-testid="stMetric"]) {
        display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .55rem;
      }
    }
    </style>
    <header class="tool-hero"><h1>Automated Data Quality Toolkit</h1>
    <p>Inspect a spreadsheet, validate your rules, and export an audit trail.</p></header>
    """,
    unsafe_allow_html=True,
)

demo_only = os.environ.get("TOOLKIT_DEMO_ONLY") == "1"
if demo_only:
    st.caption("This demo uses synthetic datasets. Run the toolkit locally to inspect your own files.")
    source = "Synthetic example"
else:
    source = st.radio("Dataset source", ["Synthetic example", "Upload file"], horizontal=True)
try:
    if source == "Synthetic example":
        demo = st.selectbox("Synthetic dataset", list(SAMPLES))
        filename, default_keys, default_rules = SAMPLES[demo]
        frame = load_table(filename, (ROOT / "data" / filename).read_bytes())
        dataset_id = filename
    else:
        st.caption("Use only files you are authorized to share with the machine running this app. Run locally for sensitive data.")
        upload = st.file_uploader("Upload CSV or Excel", type=["csv", "xlsx", "xls"],
                                  help="Maximum 20 MiB, 100,000 rows, 150 columns and 500,000 cells.")
        st.caption("Local use processes the file in this Streamlit session. Hosted use transfers it to the deployed server’s memory. The app does not intentionally save uploads or send them to external AI services.")
        if upload is None:
            st.stop()
        payload = upload.getvalue()
        filename = upload.name
        sheets = sheet_names(filename, payload)
        options = {}
        if sheets:
            st.caption("Excel imports cell values, including saved formula results when available. Recalculate and save first if you need current results.")
            options["sheet"] = st.selectbox("Worksheet", sheets)
        else:
            c1, c2 = st.columns(2)
            options["encoding"] = c1.selectbox("CSV encoding", ["utf-8-sig", "cp1252", "latin-1", "utf-16"])
            separators = {"Detect": None, "Comma": ",", "Semicolon": ";", "Tab": "\t", "Pipe": "|"}
            options["delimiter"] = separators[c2.selectbox("Separator", list(separators))]
        frame = load_table(filename, payload, **options)
        default_keys, default_rules = [], []
        dataset_id = f"{upload.file_id}-{options.get('sheet', '')}-{list(frame.columns)}"
except InputError as error:
    st.error(str(error))
    st.stop()

with st.expander("Validation rules and record key"):
    st.caption(f"Use one or more columns as a key. Add up to {MAX_RULES} custom rules.")
    keys = st.multiselect("Unique key columns", frame.columns, default=default_keys, key=f"keys:{dataset_id}")
    rule_table = st.data_editor(
        pd.DataFrame(default_rules, columns=RULE_COLUMNS, dtype="string"),
        num_rows="dynamic", hide_index=True, width="stretch", key=f"rules:{dataset_id}",
        column_config={
            "Field": st.column_config.SelectboxColumn("Field", options=list(frame.columns), required=True),
            "Check": st.column_config.SelectboxColumn("Check", options=RULE_TYPES, required=True),
            "Parameter": st.column_config.TextColumn("Parameter"),
        },
    )
    st.caption("Number range takes min:max. Allowed values takes case-sensitive choices separated by |. Other checks need no parameter.")

rules = []
for field, check, parameter in rule_table.itertuples(index=False, name=None):
    if pd.isna(field) or pd.isna(check):
        st.error("Complete the field and check for each custom rule, or remove the unfinished row.")
        st.stop()
    rules.append(Rule(field, check, "" if pd.isna(parameter) else str(parameter)))

try:
    profile, issues = inspect(frame, rules, keys)
except ValueError as error:
    st.error(str(error))
    st.stop()

for column, (label, value) in zip(st.columns(4), [
    ("Records", len(frame)), ("Fields", len(frame.columns)),
    ("Flagged records", issues["record"].nunique()), ("Rule violations", issues["severity"].eq("Violation").sum()),
]):
    column.metric(label, f"{value:,}")

overview, findings, cleaning = st.tabs(["Overview", "Findings and export", "Cleaning preview"])
with overview:
    st.subheader("Findings by check")
    if issues.empty:
        st.success("The current checks found no issues.")
    else:
        counts = issues.groupby(["check", "severity"]).size().rename("count").reset_index()
        chart = px.bar(counts, x="count", y="check", color="severity", orientation="h",
                       labels={"count": "Findings", "check": "", "severity": ""},
                       color_discrete_map={"Review": "#4c8f89", "Violation": "#9f513c"})
        chart.update_layout(height=max(330, 32 * counts["check"].nunique() + 115),
                            margin={"l": 8, "r": 22, "t": 36, "b": 15},
                            legend={"orientation": "h", "y": 1.02, "yanchor": "bottom"}, xaxis={"nticks": 7, "tickformat": ",d"})
        st.plotly_chart(chart, width="stretch", config={"displayModeBar": False})
    st.subheader("Field profile")
    st.dataframe(profile, hide_index=True, width="stretch")
    with st.expander("Source data preview"):
        st.dataframe(frame.head(100), width="stretch")
with findings:
    st.subheader("Record-level findings")
    st.caption("Record 1 is the first data record after the header. Multiple checks can flag the same record. IQR outliers mark values for review.")
    checks = st.multiselect("Filter by check", sorted(issues["check"].unique()))
    shown = issues.loc[issues["check"].isin(checks)] if checks else issues
    st.dataframe(shown.head(EVIDENCE_LIMIT), hide_index=True, width="stretch")
    if len(shown) > EVIDENCE_LIMIT:
        st.caption("The table shows up to 5,000 findings. The CSV contains every finding.")
    left, right = st.columns(2)
    left.download_button("Download HTML report", lambda: report_html(profile, issues, len(frame)), "quality-report.html",
                         "text/html", on_click="ignore")
    right.download_button("Download findings CSV", lambda: csv_bytes(issues), "findings.csv", "text/csv", on_click="ignore")
with cleaning:
    st.subheader("Prepare a cleaned copy")
    st.caption("Preview changes before export. Trimming runs first. Duplicate removal keeps the earliest identical record.")
    trim = st.checkbox("Trim leading and trailing whitespace")
    drop = st.checkbox("Remove exact duplicate records")
    if trim or drop:
        cleaned, changes = clean_copy(frame, trim=trim, drop_duplicates=drop)
        st.write(f"{len(cleaned):,} records in the copy · {len(changes):,} audit entries")
        st.dataframe(changes.head(EVIDENCE_LIMIT), hide_index=True, width="stretch")
        if len(changes) > EVIDENCE_LIMIT:
            st.caption("The preview shows up to 5,000 entries. The CSV contains the full audit.")
        st.caption("The audit includes original and cleaned cell values. Treat it as sensitive if the source is sensitive.")
        left, right = st.columns(2)
        left.download_button("Download cleaned CSV", lambda: csv_bytes(cleaned), "cleaned-data.csv", "text/csv", on_click="ignore")
        right.download_button("Download audit CSV", lambda: csv_bytes(changes), "cleanup-audit.csv", "text/csv", on_click="ignore")
    else:
        st.info("Choose an operation to preview its effect. The original data remains available throughout the session.")
st.caption("Wynnie Yang")
