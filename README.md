# Automated Data Quality Toolkit

Inspect a CSV or Excel dataset, validate record-level rules, and export a report or an auditable cleaned copy.

## Problem

Researchers and analysts need to identify unexpected values before reporting or automating work. The toolkit keeps the original uploaded values available and gives each finding a record number, field, check and explanation.

## Features

- Import CSV, XLSX or XLS in memory. Select a spreadsheet tab or CSV encoding and delimiter.
- Profile fields and flag missing values, exact duplicates, mixed formats, invalid dates and unusual numeric values.
- Check single or composite keys and define field rules for required values, uniqueness, permitted values, numeric range, integers, email and recognized date formats.
- Review charts and record-level findings. Export an HTML summary and findings CSV.
- Preview optional whitespace trimming and exact duplicate removal. Export a separate cleaned copy and a row-level audit.
- Try synthetic customer, survey and transaction examples.

## Demo

[Try the live demo](https://wynnie-yang-data-quality-toolkit.streamlit.app/) with synthetic customer, survey, and transaction data.

For a synthetic-only demo, run `streamlit run app/demo.py` from the repository root. This is also the entry point for Streamlit Community Cloud. The local app setup below includes CSV and Excel uploads.

The screenshots show the local app using fictional records.

![Application running the synthetic customer records example](assets/toolkit.png)

![Cleaning preview with original record positions and explicit actions](assets/cleaning.png)

## Data, methodology and architecture

The [synthetic examples](data/README.md) are the only bundled input data. The [validation and privacy notes](docs/methodology.md) explain the checks, cleaning order, inference thresholds and hosted data boundary. `src/ingest.py` handles file parsing, `src/checks.py` implements validation and exports, and `app/main.py` handles the Streamlit interface.

## Install and run

Use CPython 3.12 or 3.14. From the repository root:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m streamlit run app/main.py --server.address 127.0.0.1 --server.port 8762
```

Open [the local toolkit](http://127.0.0.1:8762).

## Reproducibility

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
```

Start with Customer records. The default checks expose repeated and missing key values, date issues, whitespace and an IQR outlier. The included CSVs keep demonstration behavior consistent across sessions.

## Limitations

A field type is inferred from visible values and may differ from its intended type. Excel display formatting can mask underlying numeric values, so IDs with significant leading zeroes should use text cells. Email checks evaluate structure. Date checks use the listed formats without guessing ambiguous locale conventions. Outliers require domain review. Files are limited to 20 MiB, 100,000 rows, 150 columns and 500,000 cells. Excel imports read saved cell values. Formula results need a saved cache, and the toolkit does not calculate them. Use a single rectangular table per sheet. Deploy `app/demo.py` for the synthetic-only hosted demo.

## License and author

MIT for project code and bundled examples. Dependencies retain their own licenses.

Author: Wynnie Yang
