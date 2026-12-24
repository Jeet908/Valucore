"""
UniversalIngester: reads financial files in multiple formats (.xlsx, .xls,
.csv, .json, .pdf) and returns a NormalizedFinancials instance.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Dict

import pandas as pd

from src.ingestion.detector import StandardDetector
from src.ingestion.normalizer import DataNormalizer, NormalizedFinancials
from src.ingestion.units import naming_a_unit


class UniversalIngester:
    """
    Reads a financial data file and returns canonical NormalizedFinancials.

    Supported formats
    -----------------
    .xlsx / .xls  — pandas read_excel (requires openpyxl)
    .csv          — pandas read_csv
    .json         — json.load → DataFrame
    .pdf          — table extraction via PyMuPDF (fitz); install hint if missing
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
            df = self._read_excel(path)
        elif suffix == ".csv":
            df = self._read_csv(path)
        elif suffix == ".json":
            df = self._read_json(path)
        elif suffix == ".pdf":
            df = self._read_pdf(path)
        else:
            raise ValueError(
                f"Unsupported file format '{suffix}'. "
                "Supported: .xlsx, .xls, .csv, .json, .pdf"
            )

        df = self._sanitize(df)
        return self._detect_and_normalize(df)

    def ingest_dataframe(self, df: pd.DataFrame) -> NormalizedFinancials:
        """Ingest an already-loaded DataFrame (useful for testing)."""
        df = self._sanitize(df)
        return self._detect_and_normalize(df)

    # ------------------------------------------------------------------
    # Private readers
    # ------------------------------------------------------------------

    @staticmethod
    def _read_excel(path: Path) -> pd.DataFrame:
        """
        Read the first sheet from an Excel workbook.
        Intelligently handles client ERP quirks:
        - Blank top rows
        - Merged title banner rows
        - Trailing footnote rows
        """
        import re
        with pd.ExcelFile(path) as xl:
            fin_keywords = ("revenue", "sales", "ebitda", "assets", "equity", "liability", "liabilities", "cash", "profit", "income", "balance", "trial")
            scored_sheets: list[tuple[int, Any]] = []
            for sname in xl.sheet_names:
                try:
                    preview = pd.read_excel(xl, sheet_name=sname, header=None, nrows=40, dtype=str)
                    if preview.empty:
                        continue
                    blob = " ".join(str(v).lower() for v in preview.values.ravel() if pd.notna(v))
                    sc = sum(1 for kw in fin_keywords if kw in blob)
                    scored_sheets.append((sc, sname))
                except Exception:
                    continue

            if not scored_sheets:
                return pd.read_excel(xl, sheet_name=0, header=None, dtype=str)

            scored_sheets.sort(key=lambda pair: -pair[0])
            qualifying = [sname for sc, sname in scored_sheets if sc >= 2]
            if not qualifying:
                qualifying = [scored_sheets[0][1]]

            date_col_pattern = re.compile(
                r"(fy\s*\d{2,4}|20\d{2}|19\d{2}|q[1-4]|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[-/\s]?\d{2,4}|\d{1,2}[-/](mar|dec|jun|sep|\d{1,2})[-/]\d{2,4})",
                re.IGNORECASE
            )
            label_pattern = re.compile(
                r"(particular|line item|description|account|ledger|metric|statement|item|parameter)",
                re.IGNORECASE
            )
            footnote_pattern = re.compile(
                r"^(\*|note\s*\d*|source|generated|confidential|---|prepared by|tallyprime|zoho books)",
                re.IGNORECASE
            )

            def _parse_sheet(sname: Any) -> tuple[pd.DataFrame, list[str]]:
                raw_s = pd.read_excel(xl, sheet_name=sname, header=None, dtype=str)
                if raw_s.empty:
                    return raw_s, []

                header_row_idx = 0
                best_score = -1
                max_scan = min(25, len(raw_s))

                for r_idx in range(max_scan):
                    row_vals = [
                        str(x).strip() for x in raw_s.iloc[r_idx]
                        if pd.notna(x) and str(x).strip() not in ("", "nan", "None", "NaN")
                    ]
                    if len(row_vals) < 2:
                        continue

                    score = 0
                    for val in row_vals:
                        if date_col_pattern.search(val):
                            score += 3
                        if label_pattern.search(val):
                            score += 4

                    if score > best_score and score >= 3:
                        best_score = score
                        header_row_idx = r_idx

                banners: list[str] = []
                if best_score >= 3:
                    for b_idx in range(header_row_idx):
                        for cell in raw_s.iloc[b_idx]:
                            if pd.notna(cell) and str(cell).strip() not in ("", "nan", "None", "NaN"):
                                banners.append(str(cell).strip())

                    headers = [
                        str(h).strip() if pd.notna(h) and str(h).strip() not in ("", "nan", "None")
                        else f"col_{i}"
                        for i, h in enumerate(raw_s.iloc[header_row_idx])
                    ]
                    sdf = raw_s.iloc[header_row_idx + 1:].copy()
                    sdf.columns = headers
                else:
                    sdf = pd.read_excel(xl, sheet_name=sname, header=0, dtype=str)

                valid_indices = []
                for idx, row in sdf.iterrows():
                    first_val = str(row.iloc[0]).strip() if len(row) > 0 and pd.notna(row.iloc[0]) else ""
                    if footnote_pattern.search(first_val):
                        banners.extend(naming_a_unit([first_val]))
                        continue
                    valid_indices.append(idx)
                return sdf.loc[valid_indices].reset_index(drop=True), banners

            parsed_frames: list[pd.DataFrame] = []
            all_banners: list[str] = []
            primary_df, primary_banners = _parse_sheet(qualifying[0])
            if not primary_df.empty:
                parsed_frames.append(primary_df)
                all_banners.extend(primary_banners)

            if len(qualifying) > 1 and not primary_df.empty:
                primary_label_col = primary_df.columns[0]
                primary_periods = {str(c).strip() for c in primary_df.columns[1:]}
                for extra_sheet in qualifying[1:]:
                    extra_df, extra_banners = _parse_sheet(extra_sheet)
                    if extra_df.empty or len(extra_df.columns) < 2:
                        continue
                    extra_periods = {str(c).strip() for c in extra_df.columns[1:]}
                    if primary_periods & extra_periods:
                        extra_df = extra_df.rename(columns={extra_df.columns[0]: primary_label_col})
                        parsed_frames.append(extra_df)
                        all_banners.extend(extra_banners)

            df = pd.concat(parsed_frames, ignore_index=True) if len(parsed_frames) > 1 else (parsed_frames[0] if parsed_frames else pd.DataFrame())
            if all_banners:
                df.attrs["banner_text"] = all_banners
            return df

    @staticmethod
    def _read_csv(path: Path) -> pd.DataFrame:
        import csv as _csv

        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1", "utf-16"):
            try:
                sample = path.read_text(encoding=enc, errors="strict")[:8192]
                if not sample.strip():
                    raise ValueError(f"CSV file is empty: {path.name}")
                sep = ","
                try:
                    dialect = _csv.Sniffer().sniff(sample, delimiters=",;\t|")
                    sep = dialect.delimiter
                except Exception:
                    pass
                return pd.read_csv(path, dtype=str, encoding=enc, sep=sep, on_bad_lines="skip")
            except UnicodeDecodeError:
                continue
        raise ValueError(f"Could not decode CSV file '{path.name}' with UTF-8, CP1252, Latin-1, or UTF-16.")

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

    @staticmethod
    def _read_pdf(path: Path) -> pd.DataFrame:
        """Extract tables from a PDF using PyMuPDF."""
        try:
            import fitz  # PyMuPDF  # noqa: PLC0415
        except ImportError as exc:
            raise ImportError(
                "PyMuPDF is required for PDF ingestion.\n"
                "Install it with: pip install PyMuPDF\n"
                "(Restart the Python interpreter after installation.)"
            ) from exc

        all_rows: list = []
        beside_tables: list[str] = []
        raw_text_len = 0
        with fitz.open(str(path)) as doc:
            if getattr(doc, "is_encrypted", False):
                raise ValueError("PDF is password-protected/encrypted. Please upload an unlocked text-based PDF.")

            for page in doc:
                text = page.get_text("text") or ""
                raw_text_len += len(text.strip())
                page_rows: list = []
                if hasattr(page, "find_tables"):
                    tables = page.find_tables()
                    for table in tables.tables:
                        page_rows.extend(table.extract())

                if page_rows:
                    all_rows.extend(page_rows)
                    # "(Rs in lakhs)" usually stands above the table, sometimes over two lines.
                    blocks = [block[4] for block in page.get_text("blocks")]
                    beside_tables.extend(naming_a_unit([*text.splitlines(), *blocks]))
                else:
                    import re
                    for line in text.split("\n"):
                        stripped = line.strip()
                        if not stripped:
                            continue
                        cols = [c.strip() for c in re.split(r"\s{2,}|\t+", stripped) if c.strip()]
                        all_rows.append(cols if len(cols) >= 2 else [stripped])

        if raw_text_len == 0 and not all_rows:
            raise ValueError(
                "Scanned or image-only PDF detected (no selectable text). "
                "Please export a text-based PDF, Excel (.xlsx), or CSV from your accounting software."
            )

        if not all_rows:
            raise ValueError(f"No financial tables found in PDF: {path.name}")

        # Determine header from first row
        headers = [str(h) if h else f"col_{i}" for i, h in enumerate(all_rows[0])]
        rows    = all_rows[1:]

        # Pad/truncate rows to match header length
        n = len(headers)
        padded = [
            (row + [""] * n)[:n] for row in rows
        ]
        df = pd.DataFrame(padded, columns=headers)
        if beside_tables:
            df.attrs["banner_text"] = beside_tables
        return df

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

    # ------------------------------------------------------------------
    # Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _sanitize(df: pd.DataFrame) -> pd.DataFrame:
        """
        Basic cleanup:
        - Strip whitespace from string cells and column names
        - Replace empty strings with None
        - Drop completely empty rows/columns
        - Preserve metadata attributes (attrs)
        """
        attrs = getattr(df, "attrs", {}).copy()
        df = df.copy()
        df.columns = [str(c).strip() for c in df.columns]

        for col in df.columns:
            df[col] = df[col].apply(
                lambda x: str(x).strip() if isinstance(x, str) else x
            )
            df[col] = df[col].replace({"": None, "nan": None, "NaN": None, "None": None})

        df = df.dropna(how="all").dropna(axis=1, how="all")
        df = df.reset_index(drop=True)
        df.attrs = attrs
        return df
