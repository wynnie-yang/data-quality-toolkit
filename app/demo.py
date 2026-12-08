"""Streamlit entry point for the public, synthetic-data-only demo."""

import os
from pathlib import Path
from runpy import run_path

os.environ["TOOLKIT_DEMO_ONLY"] = "1"
run_path(str(Path(__file__).with_name("main.py")), run_name="__main__")
