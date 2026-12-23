"""Build financial_engine/benchmarks/market_inputs.json from the published figures.

Usage:
    py scripts/refresh_market_inputs.py [--summary FILE]

Reads public pages only and needs no key. A source that cannot be read, or whose layout changed,
keeps its last figures and their date; the summary names it and the exit status is 1.
.github/workflows/refresh-market-inputs.yml runs this every month and proposes the result.

Sources: 10-year government bond yields from the OECD (through FRED), the Asian Development Bank and
Taiwan's central bank; the equity premium, default spreads and country risk premiums from Aswath
Damodaran; long-run inflation and real growth from the IMF's World Economic Outlook.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import httpx
import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from financial_engine.benchmarks.market_inputs import DATA_FILE, rates_from  # noqa: E402

FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="
ADB = "https://asianbondsonline.adb.org/"
TAIWAN = "https://cpx.cbc.gov.tw/API/DataAPI/Get?FileName=EG43M01en"
TAIWAN_COLUMN = "Bond market-10-year gov't bond rates in secondary market"
IMF = "https://www.imf.org/external/datamapper/api/v1/"
INFLATION, REAL_GROWTH = "PCPIPCH", "NGDP_RPCH"
STERN = "https://pages.stern.nyu.edu/~adamodar/"
PREMIUM_PAGE = f"{STERN}New_Home_Page/home.htm"
FILE_LIST = f"{STERN}New_Home_Page/datacurrent.html"
COUNTRY_FILES = f"{STERN}pc/datasets/"
COUNTRY_SHEET = "ERPs by country"
DAMODARAN = "Aswath Damodaran, NYU Stern"

HIGHEST_YIELD = 0.25
YIELD_LATE_AFTER_DAYS = 150
TIMEOUT_SECONDS = 60
PARALLEL_REQUESTS = 6

Page = Callable[[str], bytes]
Figures = Dict[str, Any]


@dataclass(frozen=True)
class Country:
    """The country a currency's rates are read from, under the name each source gives it."""

    name: str                # as written in a sentence
    risk_row: str            # row in Damodaran's country file
    imf: str
    yields: Optional[str]    # address of the 10-year yield; None where our sources publish none
    economy: str = ""        # whose growth is used, where that is a wider area

    @property
    def yield_source(self) -> str:
        if (self.yields or "").startswith(FRED):
            return "OECD, via FRED"
        return "Asian Development Bank" if (self.yields or "").startswith(ADB) else "Central Bank of the Republic of China (Taiwan)"


COUNTRIES: Dict[str, Country] = {
    "USD": Country("the United States", "United States", "USA", f"{FRED}IRLTLT01USM156N"),
    "INR": Country("India", "India", "IND", f"{FRED}INDIRLTLT01STM"),
    "EUR": Country("Germany", "Germany", "EURO", f"{FRED}IRLTLT01DEM156N", economy="the euro area"),
    "GBP": Country("the United Kingdom", "United Kingdom", "GBR", f"{FRED}IRLTLT01GBM156N"),
    "CHF": Country("Switzerland", "Switzerland", "CHE", f"{FRED}IRLTLT01CHM156N"),
    "JPY": Country("Japan", "Japan", "JPN", f"{FRED}IRLTLT01JPM156N"),
    "CAD": Country("Canada", "Canada", "CAN", f"{FRED}IRLTLT01CAM156N"),
    "AUD": Country("Australia", "Australia", "AUS", f"{FRED}IRLTLT01AUM156N"),
    "SGD": Country("Singapore", "Singapore", "SGP", f"{ADB}singapore"),
    "HKD": Country("Hong Kong", "Hong Kong", "HKG", f"{ADB}hongkong"),
    "CNY": Country("China", "China", "CHN", f"{ADB}china"),
    "TWD": Country("Taiwan", "Taiwan", "TWN", TAIWAN),
    "KRW": Country("South Korea", "Korea", "KOR", f"{FRED}IRLTLT01KRM156N"),
    "DKK": Country("Denmark", "Denmark", "DNK", f"{FRED}IRLTLT01DKM156N"),
    "SEK": Country("Sweden", "Sweden", "SWE", f"{FRED}IRLTLT01SEM156N"),
    "SAR": Country("Saudi Arabia", "Saudi Arabia", "SAU", None),
    "AED": Country("the United Arab Emirates", "United Arab Emirates", "ARE", None),
    "BRL": Country("Brazil", "Brazil", "BRA", None),
}


def _get(url: str) -> bytes:
    response = httpx.get(url, timeout=TIMEOUT_SECONDS, follow_redirects=True)
    response.raise_for_status()
    return response.content


def _last_modified(url: str) -> datetime:
    response = httpx.head(url, timeout=TIMEOUT_SECONDS, follow_redirects=True)
    response.raise_for_status()
    return parsedate_to_datetime(response.headers["last-modified"]).replace(tzinfo=None)


def _plain_text(page: bytes) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page.decode("utf-8", "replace"))))


def _found(pattern: str, text: str, what: str) -> "re.Match[str]":
    match = re.search(pattern, text)
    if match is None:
        raise ValueError(f"{what} was not found on the page")
    return match


def _long_date(text: str) -> str:
    return datetime.strptime(text, "%B %d, %Y").date().isoformat()


def _fred_yield(page: bytes) -> Tuple[str, float]:
    rows = [row for row in csv.reader(io.StringIO(page.decode("utf-8"))) if len(row) == 2]
    latest = [(day, value) for day, value in rows[1:] if value not in ("", ".")]
    if not latest:
        raise ValueError("no monthly yields in the file")
    day, value = latest[-1]
    return date.fromisoformat(day).isoformat()[:7], float(value) / 100.0


def _adb_yield(page: bytes) -> Tuple[str, float]:
    match = _found(r"Close of ([A-Z][a-z]+ \d{1,2}, \d{4}).*? 10 Year ([\d.]+) ", _plain_text(page), "The 10-year yield")
    return _long_date(match[1]), float(match[2]) / 100.0


def _taiwan_yield(page: bytes) -> Tuple[str, float]:
    data = json.loads(page)["data"]
    column = [entry["data"] for entry in data["structure"]["Table1"]].index(TAIWAN_COLUMN) + 1  # the month comes first
    latest = [(row[0], row[column]) for row in data["dataSets"] if re.fullmatch(r"\d+(\.\d+)?", row[column])]
    if not latest:
        raise ValueError("no monthly yields in the file")
    month, value = latest[-1]
    return month.replace("M", "-"), float(value) / 100.0


def _government_yield(country: Country, page: bytes) -> Figures:
    read = {FRED: _fred_yield, ADB: _adb_yield, TAIWAN: _taiwan_yield}
    day, value = next(reader for start, reader in read.items() if country.yields.startswith(start))(page)
    if not 0.0 < value < HIGHEST_YIELD:
        raise ValueError(f"a yield of {value:.2%} cannot be right")
    return {"value": round(value, 6), "date": day, "source": country.yield_source, "url": country.yields}


def _mature_premium(page: bytes) -> Figures:
    match = _found(r"Implied ERP on ([A-Z][a-z]+ \d{1,2}, \d{4}) ?= ?([\d.]+) ?%", _plain_text(page), "The implied premium")
    return {"value": round(float(match[2]) / 100.0, 6), "date": _long_date(match[1]), "source": DAMODARAN, "url": PREMIUM_PAGE}


def _newest_country_file(listing: bytes, last_modified: Callable[[str], datetime]) -> str:
    """January's file is always ctryprem.xlsx and later ones carry their month, so the newest upload decides."""
    names = set(re.findall(r"datasets/(ctryprem\w*\.xlsx)", listing.decode("utf-8", "replace"))) | {"ctryprem.xlsx"}
    return max((f"{COUNTRY_FILES}{name}" for name in sorted(names)), key=last_modified)


def _country_risk(content: bytes, url: str) -> Tuple[Figures, Dict[str, Figures]]:
    """The file's date, and each country's default spread and added equity premium."""
    sheet = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)[COUNTRY_SHEET]
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    updated = next(row[1] for row in rows if str(row[0]).startswith("Date of update"))
    header = next(i for i, row in enumerate(rows) if str(row[0]).strip() == "Country")
    titles = [str(title).strip() for title in rows[header]]
    spread, premium = titles.index("Rating-based Default Spread"), titles.index("Country Risk Premium")
    by_name = {str(row[0]).strip(): row for row in rows[header + 1:] if row[0]}
    risks = {
        code: {"default_spread": round(float(by_name[c.risk_row][spread]), 6),
               "country_risk_premium": round(float(by_name[c.risk_row][premium]), 6)}
        for code, c in COUNTRIES.items()
    }
    return {"date": updated.date().isoformat()[:7], "source": DAMODARAN, "url": url,
            "sha256": hashlib.sha256(content).hexdigest()}, risks


def _forecasts(inflation: bytes, real_growth: bytes, about: bytes) -> Tuple[Figures, Dict[str, Figures]]:
    """The last year the IMF forecasts, when its own cycle assumptions have run off."""
    prices, output = json.loads(inflation)["values"][INFLATION], json.loads(real_growth)["values"][REAL_GROWTH]
    year = max(prices["USA"])
    edition = _found(r"\(([A-Z][a-z]+ \d{4})\)", json.loads(about)["indicators"][INFLATION]["source"], "The IMF edition")[1]
    growth = {
        code: {"inflation": round(float(prices[c.imf][year]) / 100.0, 6), "real_growth": round(float(output[c.imf][year]) / 100.0, 6)}
        for code, c in COUNTRIES.items()
    }
    return {"date": datetime.strptime(edition, "%B %Y").date().isoformat()[:7], "year": int(year),
            "source": "IMF World Economic Outlook", "url": f"https://www.imf.org/external/datamapper/{INFLATION}@WEO"}, growth


class _Collector:
    """Reads sources one by one, falling back to the figures on file and noting why."""

    def __init__(self, get: Page, old: Figures) -> None:
        self._get, self._old = get, old
        self.problems: List[str] = []

    def read(self, name: str, urls: Sequence[str], parse: Callable[..., Any], kept: Any,
             dated: Callable[[Any], str]) -> Any:
        try:
            result = parse(*(self._get(url) for url in urls))
            if kept and dated(result) < dated(kept):
                raise ValueError(f"its figures ({dated(result)}) are older than those on file ({dated(kept)})")
            return result
        except Exception as exc:  # whatever went wrong, the last good figures stay and the reader is told
            if not kept:
                raise ValueError(f"{name}: {exc}; there are no earlier figures to keep") from exc
            self.problems.append(f"{name}: {exc}")
            return kept


def _fetched_together(get: Page, urls: Sequence[str]) -> Page:
    """Fetch every page at once, so the run takes seconds; a failure is raised when its page is used."""
    def attempt(url: str) -> Any:
        try:
            return get(url)
        except Exception as exc:  # re-raised below, for the source it belongs to
            return exc

    with ThreadPoolExecutor(PARALLEL_REQUESTS) as pool:
        pages = dict(zip(urls, pool.map(attempt, urls)))

    def page(url: str) -> bytes:
        found = pages[url] if url in pages else attempt(url)
        if isinstance(found, Exception):
            raise found
        return found

    return page


def collect(get: Page, last_modified: Callable[[str], datetime], old: Figures, today: date) -> Tuple[Figures, List[str]]:
    """The figures now published, and what could not be read. Figures that could not be read stay as they were."""
    imf_pages = [f"{IMF}{INFLATION}", f"{IMF}{REAL_GROWTH}", f"{IMF}indicators"]
    yield_pages = [c.yields for c in COUNTRIES.values() if c.yields]
    collector = _Collector(_fetched_together(get, [*yield_pages, *imf_pages, PREMIUM_PAGE, FILE_LIST]), old)
    on_file = old.get("currencies", {})

    def kept(*names: str) -> Dict[str, Figures]:
        return {code: {name: row[name] for name in names} for code, row in on_file.items()}

    def country_file(listing: bytes) -> Tuple[Figures, Dict[str, Figures]]:
        url = _newest_country_file(listing, last_modified)
        return _country_risk(get(url), url)

    premium = collector.read("Equity premium", [PREMIUM_PAGE], _mature_premium, old.get("mature_market_premium"), lambda f: f["date"])
    country_risk, risks = collector.read(
        "Country risk", [FILE_LIST], country_file,
        old and (old["country_risk"], kept("default_spread", "country_risk_premium")), lambda f: f[0]["date"])
    growth, forecasts = collector.read(
        "Long-run growth", imf_pages, _forecasts, old and (old["growth"], kept("inflation", "real_growth")), lambda f: f[0]["date"])

    currencies: Dict[str, Figures] = {}
    for code, country in COUNTRIES.items():
        latest = None
        if country.yields:
            latest = collector.read(f"10-year yield, {country.name}", [country.yields], lambda page, c=country: _government_yield(c, page),
                                    on_file.get(code, {}).get("government_yield"), lambda f: f["date"][:7])
        currencies[code] = {"country": country.name, "economy": country.economy or country.name, "government_yield": latest,
                            **risks[code], **forecasts[code]}
    data = {"mature_market_premium": premium, "country_risk": country_risk, "growth": growth, "currencies": currencies}
    return data, [*collector.problems, *_late(currencies, today)]


def _late(currencies: Dict[str, Figures], today: date) -> List[str]:
    """A series that stopped can still be read, so its silence has to be noticed."""
    late = []
    for row in currencies.values():
        published = row["government_yield"]
        month = published and date.fromisoformat(f"{published['date'][:7]}-01")
        if month and (today - month).days > YIELD_LATE_AFTER_DAYS:
            late.append(f"10-year yield, {row['country']}: nothing newer than {month:%B %Y} has been published")
    return late


def summary(old: Figures, new: Figures, problems: Sequence[str], today: date) -> str:
    """What moved, in rates a reader knows from the reports."""
    def shown(before: float, after: float) -> str:
        return f"{after:.2%}" if before == after else f"{before:.2%} → {after:.2%}"

    rows = []
    for code in new["currencies"]:
        after = rates_from(new, code, today)
        before = rates_from(old, code, today) if code in old.get("currencies", {}) else after
        cells = [shown(getattr(before, name), getattr(after, name)) for name in ("risk_free_rate", "equity_risk_premium", "long_run_growth")]
        if any("→" in cell for cell in cells) or not old:
            rows.append(f"| {code} | {' | '.join(cells)} |")
    lines = ["No rate moved."] if not rows else [
        "| Currency | Risk-free rate | Equity premium | Long-run growth |", "| --- | --- | --- | --- |", *rows]
    if problems:
        lines += ["", "Could not be read, so the last figures and their dates were kept:", *(f"- {problem}" for problem in problems)]
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh the published market figures.")
    parser.add_argument("--summary", help="also write the summary to this file")
    args = parser.parse_args(argv)
    old = json.loads(DATA_FILE.read_text(encoding="utf-8")) if DATA_FILE.is_file() else {}
    today = date.today()
    new, problems = collect(_get, _last_modified, old, today)
    text = summary(old, new, problems, today)
    if new != old:
        DATA_FILE.write_text(json.dumps(new, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    if args.summary:
        Path(args.summary).write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8") if hasattr(sys.stdout, "reconfigure") else None
    print(text)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
