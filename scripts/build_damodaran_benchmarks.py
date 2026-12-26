"""Build financial_engine/benchmarks/damodaran.json from Aswath Damodaran's public industry datasets.

Usage (needs xlrd, a dev-only dependency: py -m pip install xlrd):
    py scripts/build_damodaran_benchmarks.py --download
    py scripts/build_damodaran_benchmarks.py DOWNLOAD_DIR

The first fetches the 20 .xls files listed on
https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html; the second reads
copies saved under their original names (margin.xls, EVA.xls, wcdata.xls, vebitda.xls,
psdata.xls and the India, Europe and Global variants). Every figure in the output comes
from one cell of one of those files; the output records each file's URL and SHA-256 so
the figures can be checked against the published copies.
.github/workflows/refresh-market-inputs.yml runs the first every month and proposes the result.

Damodaran publishes industry aggregates (for example total receivables over total
sales across the industry), not quartiles, so the output has one benchmark value
per metric.
"""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import xlrd

OUTPUT = Path(__file__).resolve().parents[1] / "financial_engine" / "benchmarks" / "damodaran.json"
BASE_URL = "https://pages.stern.nyu.edu/~adamodar/pc/datasets/"
TIMEOUT_SECONDS = 60
DAYS_PER_YEAR = 365.0
KINDS = ("margin", "EVA", "wcdata", "vebitda", "ps")

# Parvouch region -> (file suffix, Damodaran's own name for the sample).
REGIONS: Dict[str, tuple[str, str]] = {
    "US": ("", "US companies"),
    "INDIA": ("India", "India"),
    "UK_EU": ("Europe", "Europe"),
    # Damodaran has no Asia-Pacific file; his Global sample is the closest honest match.
    "APAC": ("Global", "Global"),
}

# File stem per region suffix: psdata.xls is the US EV/Sales file, ps<Region>.xls the others.
def _file_name(kind: str, suffix: str) -> str:
    if kind == "ps":
        return "psdata.xls" if not suffix else f"ps{suffix}.xls"
    return f"{kind}{suffix}.xls"


def download(folder: Path) -> None:
    """Save the published files in the folder under their original names."""
    for suffix, _ in REGIONS.values():
        for kind in KINDS:
            name = _file_name(kind, suffix)
            response = httpx.get(BASE_URL + name, timeout=TIMEOUT_SECONDS, follow_redirects=True)
            response.raise_for_status()
            (folder / name).write_bytes(response.content)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sheet(path: Path) -> xlrd.sheet.Sheet:
    return xlrd.open_workbook(str(path)).sheet_by_name("Industry Averages")


def _header_row(sheet: xlrd.sheet.Sheet) -> int:
    for i in range(sheet.nrows):
        if str(sheet.cell_value(i, 0)).strip().lower() == "industry name":
            return i
    raise ValueError("No 'Industry Name' header row found")


# Whole-market rows ("Total Market", Europe's "Grand Total") mix every industry,
# banks included, so they are never stored as a benchmark.
AGGREGATE_ROWS = {"total market", "total market (without financials)", "grand total"}


def _number(sheet: xlrd.sheet.Sheet, row: int, col: int) -> Optional[float]:
    """A numeric cell's value; None for text, blanks and Excel errors (#DIV/0!, #N/A...),
    whose cell_value() is an integer error code, not a figure."""
    if col >= sheet.ncols or sheet.cell_type(row, col) != xlrd.XL_CELL_NUMBER:
        return None
    value = sheet.cell_value(row, col)
    return float(value) if value == value else None  # excludes NaN


def _rows(sheet: xlrd.sheet.Sheet, columns: Dict[str, int]) -> Dict[str, Dict[str, Optional[float]]]:
    """Read every industry row, keeping only the named columns (by index)."""
    out: Dict[str, Dict[str, Optional[float]]] = {}
    for i in range(_header_row(sheet) + 1, sheet.nrows):
        name = str(sheet.cell_value(i, 0)).strip()
        if not name or name.lower() in AGGREGATE_ROWS:
            continue
        out[name] = {key: _number(sheet, i, col) for key, col in columns.items()}
    return out


def _column(sheet: xlrd.sheet.Sheet, title: str, occurrence: int = 0) -> int:
    """Index of the Nth column whose header starts with `title` (case-insensitive)."""
    header = [str(v).strip().lower() for v in sheet.row_values(_header_row(sheet))]
    hits = [i for i, h in enumerate(header) if h.startswith(title.lower())]
    if len(hits) <= occurrence:
        raise ValueError(f"Column {title!r} not found")
    return hits[occurrence]


def _labelled_value(sheet: xlrd.sheet.Sheet, label: str) -> Optional[float]:
    """Value in column C of the row whose column A starts with `label` (EVA sheet inputs)."""
    for i in range(_header_row(sheet)):
        if str(sheet.cell_value(i, 0)).strip().lower().startswith(label.lower()):
            return _number(sheet, i, 2)
    return None


def _date(sheet: xlrd.sheet.Sheet) -> str:
    return xlrd.xldate_as_datetime(sheet.cell_value(0, 1), 0).date().isoformat()


def _pct(value: Optional[float]) -> Optional[float]:
    return round(value * 100.0, 2) if value is not None else None


def _days(numerator_to_sales: Optional[float], base_to_sales: Optional[float] = 1.0) -> Optional[float]:
    if numerator_to_sales is None or not base_to_sales:
        return None
    return round(numerator_to_sales / base_to_sales * DAYS_PER_YEAR, 1)


def build_region(folder: Path, suffix: str) -> Dict[str, Any]:
    files = {kind: folder / _file_name(kind, suffix) for kind in KINDS}
    margin, eva, wc, veb, ps = (_sheet(files[k]) for k in KINDS)

    m = _rows(margin, {
        "firms": 1,
        "ebitda_to_sales": _column(margin, "EBITDA/Sales"),
        "cogs_to_sales": _column(margin, "COGS/Sales"),
    })
    e = _rows(eva, {
        "beta": _column(eva, "Beta"),
        "roc": _column(eva, "ROC"),
        "cost_of_capital": _column(eva, "Cost of Capital"),
        "roc_minus_wacc": _column(eva, "(ROC - WACC)"),
    })
    w = _rows(wc, {
        "ar_to_sales": _column(wc, "Acc Rec"),
        "inventory_to_sales": _column(wc, "Inventory"),
        "ap_to_sales": _column(wc, "Acc Pay"),
    })
    # First EV/EBITDA column is the "only positive EBITDA firms" sample.
    v = _rows(veb, {"firms": 1, "ev_ebitda": _column(veb, "EV/EBITDA", 0)})
    p = _rows(ps, {"ev_sales": _column(ps, "EV/Sales")})

    industries: Dict[str, Dict[str, Any]] = {}
    for name, mrow in m.items():
        erow, wrow = e.get(name, {}), w.get(name, {})
        cogs = mrow.get("cogs_to_sales")
        dso = _days(wrow.get("ar_to_sales"))
        # Inventory and payables are reported against sales; restate them on COGS,
        # the basis Parvouch uses for the client's own DIO and DPO.
        dio = _days(wrow.get("inventory_to_sales"), cogs)
        dpo = _days(wrow.get("ap_to_sales"), cogs)
        ccc = round(dso + dio - dpo, 1) if None not in (dso, dio, dpo) else None
        industries[name] = {
            # Firm counts differ by file; "firms" is the margin file's sample and
            # "ev_ebitda_firms" the EV/EBITDA file's.
            "firms": int(mrow["firms"]) if mrow.get("firms") else None,
            "ev_ebitda_firms": int(v[name]["firms"]) if v.get(name, {}).get("firms") else None,
            "ebitda_margin_pct": _pct(mrow.get("ebitda_to_sales")),
            "dso_days": dso,
            "dio_days": dio,
            "dpo_days": dpo,
            "ccc_days": ccc,
            "roic_pct": _pct(erow.get("roc")),
            "cost_of_capital_pct": _pct(erow.get("cost_of_capital")),
            "roic_wacc_spread_bps": round(erow["roc_minus_wacc"] * 10000.0, 0) if erow.get("roc_minus_wacc") is not None else None,
            "beta": round(erow["beta"], 3) if erow.get("beta") is not None else None,
            "ev_ebitda": round(v[name]["ev_ebitda"], 2) if v.get(name, {}).get("ev_ebitda") is not None else None,
            "ev_sales": round(p[name]["ev_sales"], 2) if p.get(name, {}).get("ev_sales") is not None else None,
        }

    file_info = {k: {"url": BASE_URL + f.name, "sha256": _sha256(f), "updated": _date(_sheet(f))} for k, f in files.items()}
    return {
        # The oldest file decides the region's date: Damodaran does not refresh every
        # file each year (EVAGlobal.xls, for one, can lag a year behind).
        "updated": min(f["updated"] for f in file_info.values()),
        "sample": str(margin.cell_value(2, 5)).strip(),
        # The EVA sheet's own cost-of-capital inputs, in US dollars.
        "usd_risk_free_rate": _labelled_value(eva, "Long Term Treasury"),
        "usd_equity_risk_premium": _labelled_value(eva, "Risk Premium"),
        "files": file_info,
        "industries": industries,
    }


def build(folder: Path) -> Dict[str, Any]:
    regions = {key: build_region(folder, suffix) for key, (suffix, _) in REGIONS.items()}
    return {
        "source": "Aswath Damodaran, NYU Stern, industry datasets",
        "source_page": "https://pages.stern.nyu.edu/~adamodar/New_Home_Page/datacurrent.html",
        "method": (
            "Industry aggregates as published. DSO = receivables/sales x 365. DIO and DPO = "
            "(inventory or payables)/sales divided by COGS/sales, x 365. CCC = DSO + DIO - DPO. "
            "EV/EBITDA is Damodaran's positive-EBITDA sample."
        ),
        "regions": regions,
    }


def main(argv: List[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    if argv[1] == "--download":
        with tempfile.TemporaryDirectory() as folder:
            download(Path(folder))
            data = build(Path(folder))
    else:
        data = build(Path(argv[1]))
    OUTPUT.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {OUTPUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
