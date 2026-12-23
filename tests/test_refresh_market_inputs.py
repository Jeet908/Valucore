"""The monthly check reads each published source, keeps what it cannot read, and says so."""
from __future__ import annotations

import io
import json
from datetime import date, datetime
from functools import lru_cache

import openpyxl
import pytest

from financial_engine.benchmarks.market_inputs import rates_from
from scripts import refresh_market_inputs as refresh

TODAY = date(2027, 1, 20)
HOME = (b"<p>Implied ERP on January 1, 2027 = <b>4.50 %</b> (Trailing 12 month, with adjusted payout); 3.97% (Trailing"
        b" 12 month cash yield)</p><p>Implied ERP in previous month = 4.62%</p>")
LISTING = b'<a href="../pc/datasets/ctryprem.xlsx">x</a> <a href="../pc/archives/ctrypremJuly25.xlsx">x</a> ' \
          b'<a href="../pc/datasets/ctrypremJuly26.xlsx">x</a>'


@lru_cache(maxsize=None)  # a workbook records when it was made, so making it twice gives two different files
def _country_file(updated=datetime(2027, 1, 5), spread=0.01, header="Rating-based Default Spread"):
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "ERPs by country"
    ws.append(["Country and Equity Risk Premiums"])
    ws.append(["Date of update:", updated])
    ws.append(["Country", "Africa", "Moody's rating", header, "Total Equity Risk Premium", "Country Risk Premium"])
    for country in refresh.COUNTRIES.values():
        ws.append([f"{country.risk_row} ", "Region", "A1", spread, 0.06, spread * 1.5])
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def _imf(code):
    figures = {c.imf: {"2030": 9.9, "2031": 2.0 if code == "PCPIPCH" else 1.0} for c in refresh.COUNTRIES.values()}
    return json.dumps({"values": {code: figures}}).encode()


def _page(url):
    if "fredgraph" in url:
        return b"observation_date,X\n2026-11-01,4.90\n2026-12-01,5.00\n2027-01-01,.\n"
    if "asianbondsonline" in url:
        return (b"<h4>Market Watch</h4><small>Close of January 19, 2027</small><td>5 Year</td><td>1.9</td>"
                b"<td>10&nbsp;Year</td>\n<td>2.100</td><td>&#9650 0.1</td>")
    if "cbc.gov.tw" in url:
        names = [{"data": "Government bonds-10-year"}, {"data": "Bond market-10-year gov't bond rates in secondary market"}]
        rows = [["2026M11", "9.9", "1.95"], ["2026M12", "9.9", "2.00"], ["2027M01", "9.9", "-"]]
        return json.dumps({"data": {"structure": {"Table1": names}, "dataSets": rows}}).encode()
    if url.endswith("/indicators"):
        return json.dumps({"indicators": {"PCPIPCH": {"source": "World Economic Outlook (October 2026)"}}}).encode()
    if "datamapper" in url:
        return _imf(url.rsplit("/", 1)[1])
    if url.endswith("home.htm"):
        return HOME
    if url.endswith("datacurrent.html"):
        return LISTING
    if url.endswith(".xlsx"):
        return _country_file()
    raise AssertionError(url)


def _modified(url):
    return datetime(2027, 1, 8) if url.endswith("ctryprem.xlsx") else datetime(2026, 7, 10)


@pytest.fixture
def first():
    data, problems = refresh.collect(_page, _modified, {}, TODAY)
    assert problems == []
    return data


def test_each_source_is_read_with_its_date(first):
    usd, cny, twd, sar = (first["currencies"][c] for c in ("USD", "CNY", "TWD", "SAR"))
    assert (usd["government_yield"]["value"], usd["government_yield"]["date"]) == (0.05, "2026-12")
    assert (cny["government_yield"]["value"], cny["government_yield"]["date"]) == (0.021, "2027-01-19")
    assert (twd["government_yield"]["value"], twd["government_yield"]["date"]) == (0.02, "2026-12")
    assert sar["government_yield"] is None
    assert (usd["inflation"], usd["real_growth"], first["growth"]["year"], first["growth"]["date"]) == (0.02, 0.01, 2031, "2026-10")
    assert (first["mature_market_premium"]["value"], first["mature_market_premium"]["date"]) == (0.045, "2027-01-01")
    assert (usd["default_spread"], usd["country_risk_premium"], first["country_risk"]["date"]) == (0.01, 0.015, "2027-01")


def test_the_file_covers_every_currency_and_can_be_valued_on(first):
    from financial_engine.core.types import Currency

    assert set(first["currencies"]) == {c.value for c in Currency}
    assert rates_from(first, "USD", TODAY).risk_free_rate == 0.04


@pytest.mark.parametrize("newest", ["ctryprem.xlsx", "ctrypremJuly26.xlsx"])
def test_only_the_newest_country_file_is_fetched(newest):
    """January's edition always has the same name; a later one is a file of its own that January's then overtakes."""
    fetched = []
    refresh.collect(lambda url: fetched.append(url) or _page(url),
                    lambda url: datetime(2027, 1, 8 if url.endswith(newest) else 2), {}, TODAY)
    assert [url.rsplit("/", 1)[1] for url in fetched if url.endswith(".xlsx")] == [newest]


@pytest.mark.parametrize("broken", ["fredgraph", "asianbondsonline", "cbc.gov.tw", "datamapper", "home.htm", ".xlsx"])
def test_a_source_that_cannot_be_read_keeps_its_last_figures_and_is_named(first, broken):
    def page(url):
        if broken in url:
            raise ConnectionError("blocked")
        return _page(url)

    data, problems = refresh.collect(page, _modified, first, TODAY)
    assert data == first
    assert problems and all("blocked" in problem for problem in problems)


def test_a_page_that_changed_its_layout_is_not_guessed_at(first):
    data, problems = refresh.collect(
        lambda url: b"<html>new design</html>" if url.endswith("home.htm") else _page(url), _modified, first, TODAY)
    assert data == first and len(problems) == 1


def test_a_renamed_column_is_not_guessed_at(first):
    data, problems = refresh.collect(
        lambda url: _country_file(header="Something else") if url.endswith(".xlsx") else _page(url), _modified, first, TODAY)
    assert data == first and len(problems) == 1


def test_an_older_file_never_replaces_newer_figures(first):
    data, problems = refresh.collect(
        lambda url: _country_file(datetime(2026, 7, 1), 0.02) if url.endswith(".xlsx") else _page(url), _modified, first, TODAY)
    assert data == first and "older" in problems[0]


@pytest.mark.parametrize("value", [b"497.0", b"0", b"-0.4"])
def test_an_impossible_yield_is_refused(first, value):
    data, problems = refresh.collect(
        lambda url: b"observation_date,X\n2026-12-01," + value if "fredgraph" in url else _page(url), _modified, first, TODAY)
    assert data == first and problems


def test_a_source_that_stopped_publishing_is_named(first):
    _, problems = refresh.collect(_page, _modified, first, date(2027, 9, 1))
    assert any("December 2026" in problem for problem in problems)


def test_the_first_build_needs_every_source():
    with pytest.raises(ValueError, match="no earlier figures"):
        refresh.collect(lambda url: _page(url) if "fredgraph" not in url else b"", _modified, {}, TODAY)


def test_the_summary_shows_each_rate_that_moved(first):
    newer = json.loads(json.dumps(first))
    newer["currencies"]["USD"]["government_yield"]["value"] = 0.055
    text = refresh.summary(first, newer, ["Bank C: blocked"], TODAY)
    usd = next(line for line in text.splitlines() if line.startswith("| USD"))
    assert "4.00% → 4.50%" in usd and usd.count("→") == 1
    assert "| INR" not in text  # nothing moved
    assert "Bank C: blocked" in text


def test_a_run_writes_the_file_and_reports_problems(first, tmp_path, monkeypatch):
    target, report = tmp_path / "market_inputs.json", tmp_path / "summary.md"
    monkeypatch.setattr(refresh, "DATA_FILE", target)
    monkeypatch.setattr(refresh, "_get", _page)
    monkeypatch.setattr(refresh, "_last_modified", _modified)
    assert refresh.main(["--summary", str(report)]) == 0
    assert set(json.loads(target.read_text(encoding="utf-8"))["currencies"]) == set(refresh.COUNTRIES)

    def blocked(url):
        raise ConnectionError("blocked")

    before = target.read_bytes()
    monkeypatch.setattr(refresh, "_get", blocked)
    assert refresh.main(["--summary", str(report)]) == 1
    assert target.read_bytes() == before
    assert "blocked" in report.read_text(encoding="utf-8")
