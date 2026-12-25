"""
UniversalIngester: reads financial files in multiple formats (.xlsx, .xls,
.csv, .json, .pdf) and returns a NormalizedFinancials instance.
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Dict

import pandas as pd

from src.ingestion.csv_files import read_csv
from src.ingestion.detector import StandardDetector
from src.ingestion.normalizer import DataNormalizer, NormalizedFinancials
from src.ingestion.pdf_files import read_pdf
from src.ingestion.statements import accounts_table
from src.ingestion.workbooks import read_workbook

# PyMuPDF does not support threads: used by two at once it can give wrong results or crash Python.
# https://pymupdf.readthedocs.io/en/latest/recipes-multiprocessing.html
_ONE_PDF_AT_A_TIME = threading.Lock()


class UniversalIngester:
    """
    Reads a financial data file and returns canonical NormalizedFinancials.

    Supported formats
    -----------------
    .xlsx / .xls  — every sheet, with openpyxl or xlrd (workbooks.py)
    .csv          — any encoding and separator (csv_files.py)
    .json         — json.load → DataFrame
    .pdf          — the words on every page, by where they stand (pdf_files.py)
    """

    def __init__(self) -> None:
        self._detector  = StandardDetector()
        self._normalizer = DataNormalizer()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def ingest_file(self, file_path: str) -> NormalizedFinancials:
        """
        Load ``file_path``, auto-detect accounting conventions, normalise,
        and return a :class:`NormalizedFinancials` instance.

        Parameters
        ----------
        file_path : str
            Absolute or relative path to the financial data file.

        Returns
        -------
        NormalizedFinancials
        """
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        suffix = path.suffix.lower()

        if suffix in {".xlsx", ".xls"}:
            tables = read_workbook(path)
        elif suffix == ".csv":
            tables = read_csv(path)
        elif suffix == ".json":
            tables = [self._read_json(path)]
        elif suffix == ".pdf":
            with _ONE_PDF_AT_A_TIME:
                tables = read_pdf(path)
        else:
            raise ValueError(
                f"Unsupported file format '{suffix}'. "
                "Supported: .xlsx, .xls, .csv, .json, .pdf"
            )

        return self._detect_and_normalize(accounts_table(tables))

    def ingest_dataframe(self, df: pd.DataFrame) -> NormalizedFinancials:
        """Ingest an already-loaded DataFrame (useful for testing)."""
        return self._detect_and_normalize(accounts_table([df]))

    # ------------------------------------------------------------------
    # Private readers
    # ------------------------------------------------------------------

    @staticmethod
    def _read_json(path: Path) -> pd.DataFrame:
        with open(path, "r", encoding="utf-8") as f:
            data: Any = json.load(f)

        if isinstance(data, list):
            return pd.DataFrame(data)
        elif isinstance(data, dict):
            # Try common shapes: {"data": [...]} or orient=records/index/columns
            if "data" in data and isinstance(data["data"], list):
                return pd.DataFrame(data["data"])
            # orient=columns → {col: {index: value}}
            try:
                return pd.DataFrame.from_dict(data)
            except ValueError:
                return pd.DataFrame([data])
        else:
            raise ValueError(f"Cannot parse JSON structure: {type(data)}")

    # ------------------------------------------------------------------
    # Detection + normalization
    # ------------------------------------------------------------------

    def _detect_and_normalize(self, df: pd.DataFrame) -> NormalizedFinancials:
        standard   = self._detector.detect_accounting_standard(df)
        currency_info = self._detector.detect_currency_unit(df)
        fy_info    = self._detector.detect_fiscal_year(df)

        detection_result: Dict[str, Any] = {
            "standard":      standard,
            "currency":      currency_info["currency"],
            "unit":          currency_info["unit"],
            "multiplier":    currency_info["multiplier"],
            "currency_named": currency_info["currency_named"],
            "fy_end_month":  fy_info["fy_end_month"],
            "periodicity":   fy_info["periodicity"],
            "columns":       fy_info["columns"],
        }

        return self._normalizer.normalize(df, detection_result)
