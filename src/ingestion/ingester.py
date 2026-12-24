"""
UniversalIngester: reads financial files in multiple formats (.xlsx, .xls,
.csv, .json, .pdf) and returns a NormalizedFinancials instance.
"""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from contextlib import suppress
from itertools import islice
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

import pandas as pd

from src.ingestion.detector import StandardDetector
from src.ingestion.headings import LINES_READ, heading_row
from src.ingestion.normalizer import DataNormalizer, NormalizedFinancials
from src.ingestion.units import naming_a_unit

_SEPARATORS = ";\t|,"  # the comma last, as amounts and names may hold one too


def _csv_rows(lines: Sequence[str], separator: str) -> List[Tuple[int, List[str]]]:
    """The first rows of a CSV file and the line each starts on: a cell in quotation marks may run over several lines."""
    rows: List[Tuple[int, List[str]]] = []
    reader, start = csv.reader(lines, delimiter=separator), 0
    with suppress(csv.Error):  # a cell too long for this module, though not for pandas
        for cells in islice(reader, LINES_READ):
            rows.append((start, cells))
            start = reader.line_num
    return rows


def _separator(lines: Sequence[str]) -> str:
    """The one that splits the most lines into the same number of cells, whatever stands above the table."""
    def lines_split(separator: str) -> int:
        widths = Counter(len(cells) for _, cells in _csv_rows(lines, separator) if len(cells) > 1)
        return max(widths.values(), default=0)

    counts = {separator: lines_split(separator) for separator in _SEPARATORS}
    return max(_SEPARATORS, key=counts.__getitem__) if any(counts.values()) else ","


def _csv_table(text: str) -> pd.DataFrame:
    """The table in a CSV file from its headings on, with what stands above them as `banner_text`."""
    lines = io.StringIO(text).readlines()
    separator = _separator(lines)
    rows = _csv_rows(lines, separator)
    heading = heading_row([cells for _, cells in rows]) or 0
    first_line = rows[heading][0] if heading else 0
    df = pd.read_csv(io.StringIO("".join(lines[first_line:])), dtype=str, sep=separator, on_bad_lines="skip")
    df.attrs["banner_text"] = [cell.strip() for _, cells in rows[:heading] for cell in cells if cell.strip()]
    return df


def _column_names(headings: Sequence[str]) -> List[str]:
    """A name of its own for every column: of two with the same name, only the first would be read."""
    seen: Counter[str] = Counter()
    names = []
    for place, heading in enumerate(headings):
        name = heading or f"col_{place}"
        seen[name] += 1
        names.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return names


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

            footnote_pattern = re.compile(
                r"^(\*|note\s*\d*|source|generated|confidential|---|prepared by|tallyprime|zoho books)",
                re.IGNORECASE
            )

            def _parse_sheet(sname: Any) -> tuple[pd.DataFrame, list[str]]:
                raw_s = pd.read_excel(xl, sheet_name=sname, header=None, dtype=str)
                if raw_s.empty:
                    return raw_s, []

                rows = [[str(cell).strip() for cell in row] for row in raw_s.head(LINES_READ).fillna("").to_numpy()]
                heading = heading_row(rows)
                if heading is None:
                    sdf, banners = pd.read_excel(xl, sheet_name=sname, header=0, dtype=str), []
                else:
                    sdf = raw_s.iloc[heading + 1:].copy()
                    sdf.columns = _column_names(rows[heading])
                    banners = [cell for row in rows[:heading] for cell in row if cell]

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
        for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1", "utf-16"):
            try:
                text = path.read_text(encoding=enc)
            except UnicodeDecodeError:
                continue
            if not text.strip():
                raise ValueError(f"CSV file is empty: {path.name}")
            return _csv_table(text)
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
