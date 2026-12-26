"""Rented shops, offices and machines that a company shows as its own: they count as fixed assets wherever their lease debt counts."""
from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any, List

import pandas as pd
import pytest

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials, fields_named
from tests.made_files import FORMATS, read_file

SALES = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660]]
EBITDA, CHARGE = ["EBITDA", 200, 220], ["Depreciation and amortisation expense", 50, 52]
PROFIT = [["Finance costs", 15, 16], ["Profit before tax", 135, 152], ["Tax expense", 34, 38], ["Profit after tax", 101, 114]]
INCOME = [*SALES, EBITDA, CHARGE, *PROFIT]
EQUIPMENT, LEASED, PATENTS = ["Property, plant and equipment", 100, 110], ["Right-of-use assets", 150, 155], ["Intangible assets", 80, 75]
LEASE = ["Lease liabilities", 160, 165]


def _totals(*leases: List[Any]) -> List[List[Any]]:
    return [["Cash and cash equivalents", 50, 60], ["Total assets", 500, 520], ["Borrowings", 50, 50], *leases, ["Total equity and liabilities", 500, 520]]


def _table(rows: List[List[Any]]) -> NormalizedFinancials:
    return UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))


def _read(*assets: List[Any], leases: Any = (LEASE,), income: Any = INCOME) -> NormalizedFinancials:
    return _table([*income, *assets, *_totals(*leases)])


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("assets", list(itertools.permutations([EQUIPMENT, LEASED, PATENTS])), ids=lambda lines: " ".join(name.split()[0] for name, *_ in lines))
def test_the_order_of_the_lines_does_not_matter(tmp_path: Path, write: Any, assets: Any) -> None:
    read = read_file(write(tmp_path, [["Particulars (Rs in lakhs)", "FY24", "FY25"], *INCOME, *assets, *_totals(LEASE)]))
    assert (read.net_fixed_assets, read.other_assets, read.debt) == ([330, 340], [120, 120], [210, 215])


@pytest.mark.parametrize("name", [
    "Right-of-use assets", "Right of use assets", "Right-of-use asset", "(b) Right-of-use assets", "Right-of-use assets, net", "Net right-of-use assets", "Right-of-use (ROU) assets",
    "ROU assets", "Right-to-use assets", "Right to use asset", "Leased assets", "Assets under finance lease", "Assets taken on lease", "Finance lease right-of-use assets",
    "Right-of-use assets - land and buildings", "Right-of-use assets - plant and equipment", "Property, plant and equipment - right-of-use assets",
    "Right-of-use assets, less accumulated depreciation", "Right-of-use assets, net of accumulated depreciation of $75",
    "Right-of-use assets (net of accumulated depreciation and impairment)", "Right of use assets (Note 4)",
])
def test_leased_assets_wear_out_like_equipment(name: str) -> None:
    line = [name, 150, 155]
    for read in (_read(EQUIPMENT, line), _read(line, EQUIPMENT)):
        assert (read.net_fixed_assets, read.debt) == ([250, 265], [210, 215])
    assert _read(line).net_fixed_assets == [150, 155]


@pytest.mark.parametrize("name", [
    "Operating lease right-of-use assets", "Operating lease right-of-use assets, net", "Right-of-use assets - operating leases", "Assets given on lease", "Assets under operating lease",
    "Finance lease receivables", "Deferred tax on right-of-use assets", "Additions to right-of-use assets", "Right-of-use assets obtained in exchange for lease liabilities",
    "Right-of-use assets obtained in the year", "Right-of-use asset additions", "Right-of-use asset impairment", "Rent receivable on leased assets",
    "Impairment of right-of-use assets", "Gain on termination of right-of-use assets", "Payments for right-of-use assets", "Lease deposits", "Other assets including right-of-use assets",
])
def test_what_is_no_leased_asset_of_its_own_is_not_added(name: str) -> None:
    for assets in ([EQUIPMENT, [name, 150, 155]], [[name, 150, 155], EQUIPMENT]):
        read = _read(*assets)
        assert (read.net_fixed_assets, read.debt) == ([100, 110], [210, 215])


@pytest.mark.parametrize("name", ["Operating lease liabilities", "Current portion of operating lease liabilities", "Operating lease obligations"])
def test_assets_whose_rent_is_among_the_costs_do_not_count(name: str) -> None:
    """American rules keep the rent of an operating lease among the costs. Its liability is not counted as a debt either."""
    rent = [name, 160, 165]
    for assets in ([EQUIPMENT, LEASED], [LEASED, EQUIPMENT]):
        read = _read(*assets, leases=[rent])
        assert (read.net_fixed_assets, read.debt) == ([100, 110], [50, 50])
    assert _read(LEASED, leases=[rent]).net_fixed_assets == [None, None]
    assert _read(["Operating lease right-of-use assets", 150, 155], leases=[rent]).net_fixed_assets == [None, None]
    assets = [["Finance lease right-of-use assets", 20, 25], ["Operating lease right-of-use assets", 130, 130]]
    both = _read(EQUIPMENT, *assets, leases=[["Finance lease liabilities", 21, 26], rent])
    assert (both.net_fixed_assets, both.debt) == ([120, 135], [71, 76])


def test_leased_assets_count_where_the_file_does_not_show_the_lease_debt() -> None:
    assert _read(EQUIPMENT, LEASED, leases=[]).net_fixed_assets == [250, 265]


def test_the_rent_of_a_short_lease_says_nothing_about_the_leased_assets() -> None:
    income = [*SALES, ["Operating lease rent", 5, 5], EBITDA, CHARGE, *PROFIT]
    assert _read(EQUIPMENT, LEASED, income=income).net_fixed_assets == [250, 265]


@pytest.mark.parametrize("name", [
    "Property, plant and equipment (including right-of-use assets)", "Property, plant and equipment and right-of-use assets", "Property, plant and equipment, including right-of-use assets",
    "Right-of-use assets and property, plant and equipment", "Fixed assets including leased assets", "Property, plant & equipment & ROU assets",
])
def test_one_line_for_owned_and_leased_assets_counts_once(name: str) -> None:
    whole = [name, 250, 265]
    assert _read(whole).net_fixed_assets == [250, 265]
    assert _read(whole, LEASED).net_fixed_assets == [250, 265]


def test_equipment_that_leaves_the_leased_assets_out_does_not_hide_them() -> None:
    assert _read(["Property, plant and equipment (excluding right-of-use assets)", 100, 110], LEASED).net_fixed_assets == [250, 265]
    both = ["Property, plant and equipment and intangible assets", 180, 185]
    assert _read(both, LEASED).net_fixed_assets == _read(both, PATENTS, LEASED).net_fixed_assets == [330, 340]


def test_a_total_and_its_parts_count_once() -> None:
    kinds = [["Right-of-use assets - land", 50, 50], ["Right-of-use assets - buildings", 100, 105]]
    assert _read(EQUIPMENT, *kinds).net_fixed_assets == _read(EQUIPMENT, *kinds, ["Total right-of-use assets", 150, 155]).net_fixed_assets == [250, 265]
    owned, whole = [["Buildings", 60, 70], ["Machinery", 40, 40]], ["Fixed assets", 250, 265]
    assert _read(*owned, LEASED, whole).net_fixed_assets == _read(whole, *owned, LEASED).net_fixed_assets == [250, 265]
    assert _read(["Fixed assets", 250, 265], EQUIPMENT, LEASED).net_fixed_assets == [250, 265]
    assert _read(EQUIPMENT, LEASED, ["Total property and equipment", 250, 265]).net_fixed_assets == [250, 265]


def test_leased_assets_count_at_their_net_figure() -> None:
    cost, worn, net = ["Right-of-use assets", 200, 230], ["Less: accumulated depreciation", 50, 75], ["Net right-of-use assets", 150, 155]
    assert _read(EQUIPMENT, cost, worn, net).net_fixed_assets == _read(EQUIPMENT, cost, worn).net_fixed_assets == [250, 265]
    assert _read(cost, ["Less: accumulated amortisation", 50, 75], EQUIPMENT).net_fixed_assets == [250, 265]
    assert _read(EQUIPMENT, ["Goodwill", 40, 40], cost, worn, net).net_fixed_assets == [250, 265]
    bought = [["Property, plant and equipment", 300, 330], ["Less: accumulated depreciation", 200, 220], ["Property, plant and equipment, net", 100, 110]]
    assert _read(*bought, cost, worn, net).net_fixed_assets == _read(*bought, LEASED).net_fixed_assets == [250, 265]
    assert _read(bought[0], cost, ["Less: accumulated depreciation", 250, 295], ["Net block", 250, 265]).net_fixed_assets == [250, 265]
    assert _read(PATENTS, cost, worn, *bought).net_fixed_assets == _read(*bought, PATENTS, cost, worn).net_fixed_assets == [330, 340]
    assert _read(EQUIPMENT, ["Right-of-use assets at cost", 200, 230], LEASED).net_fixed_assets == [250, 265]


def test_a_total_of_the_depreciation_so_far_is_taken_off_once() -> None:
    worn = [["Less: accumulated depreciation", -150, -160], ["Less: accumulated amortisation", -50, -60], ["Total", -200, -220]]
    for cost in (["Property, plant and equipment", 300, 330], ["Right-of-use assets", 300, 330]):
        assert _read(cost, *worn).net_fixed_assets == _read(cost, *worn, ["Net block", 100, 110]).net_fixed_assets == [100, 110]


def test_a_year_without_leased_assets_keeps_the_equipment() -> None:
    assert _read(EQUIPMENT, ["Right-of-use assets", None, 155]).net_fixed_assets == [100, 265]


# ---- The charge for the year ----

@pytest.mark.parametrize("name", [
    "Depreciation on right-of-use assets", "Depreciation of right-of-use assets", "Depreciation - ROU assets", "Amortisation of right-of-use assets", "Amortisation", "Amortization expense",
    "Amortisation of intangible assets", "Depreciation on leased assets", "Less: Amortisation", "Amortisation (Note 5)",
])
@pytest.mark.parametrize("ebitda", [[EBITDA], []], ids=["with EBITDA", "without EBITDA"])
def test_depreciation_on_two_lines_is_added_up(name: str, ebitda: Any) -> None:
    for lines in ([["Depreciation", 28, 30], [name, 22, 22]], [["Depreciation", 28, 30], [name, 22, 22], ["Total depreciation and amortisation", 50, 52]]):
        read = _read(EQUIPMENT, LEASED, income=[*SALES, *ebitda, *lines, *PROFIT])
        assert read.depreciation == [50, 52]


def test_depreciation_on_three_lines_is_added_up() -> None:
    lines = [["Depreciation", 20, 21], ["Depreciation on right-of-use assets", 22, 22], ["Amortisation of intangible assets", 8, 9]]
    assert _read(EQUIPMENT, LEASED, income=[*SALES, EBITDA, *lines, *PROFIT]).depreciation == [50, 52]


@pytest.mark.parametrize("name", [
    "Of which depreciation on right-of-use assets", "Including amortisation", "Depreciation rate", "Amortisation of debt issuance costs", "Amortisation of deferred revenue",
    "Amortization of operating lease right-of-use assets", "Depreciation as per Income Tax Act",
])
def test_other_lines_below_the_depreciation_are_not_added(name: str) -> None:
    for charge in (CHARGE, ["Depreciation", 50, 52]):
        assert _read(EQUIPMENT, income=[*SALES, charge, [name, 22, 22], *PROFIT]).depreciation == [50, 52]


@pytest.mark.parametrize("name", ["Depreciation on right-of-use assets", "Amortisation of intangible assets", "Amortisation"])
def test_a_part_of_the_depreciation_listed_again_is_not_added(name: str) -> None:
    part = [name, 22, 22]
    for income in ([EBITDA, CHARGE, part], [CHARGE, part], [EBITDA, ["Depreciation", 50, 52], part], [EBITDA, ["Depreciation", -50, -52], [name, -22, -22]]):
        assert _read(EQUIPMENT, LEASED, income=[*SALES, *income, *PROFIT]).depreciation == [50, 52]


def test_the_profit_shows_whether_the_first_line_is_the_whole_depreciation() -> None:
    both, more = ["Depreciation and amortisation", 28, 30], ["Depreciation on right-of-use assets", 22, 22]
    small = ["Depreciation and amortisation", 10, 11]  # it cannot hold the next line
    assert _table([["Revenue", 1000, 1100], ["Zakat", 3, 4], small, more, ["Profit before tax", 100, 110]]).depreciation == [32, 33]
    assert _read(EQUIPMENT, LEASED, income=[*SALES, EBITDA, both, more, *PROFIT]).depreciation == [50, 52]
    ebit, one_off = ["EBIT", 150, 168], [["Finance costs", 15, 16], ["Exceptional items", 30, 40], ["Profit before tax", 105, 112], ["Tax expense", 26, 28]]
    assert _read(EQUIPMENT, LEASED, income=[*SALES, EBITDA, both, more, ebit, *one_off]).depreciation == [50, 52]
    assert _read(EQUIPMENT, LEASED, income=[*SALES, EBITDA, ["Depreciation", 50, 52], more, ebit, *one_off]).depreciation == [50, 52]


def test_small_amounts_that_rounding_could_explain_are_added_up() -> None:
    income = [["Revenue from operations", 100, 110], ["Cost of goods sold", 60, 66], ["EBITDA", 20, 22], ["Depreciation", 3, 3], ["Amortisation", 1, 1], ["Finance costs", 2, 2], ["Profit before tax", 14, 16]]
    assert _read(EQUIPMENT, income=income).depreciation == [4, 4]


def test_depreciation_given_again_is_not_added() -> None:
    charge = ["Depreciation", 50, 52]
    assert _read(EQUIPMENT, income=[*SALES, charge, CHARGE, *PROFIT]).depreciation == [50, 52]
    flows = [["Net cash from operating activities", 90, 95], ["Depreciation", 28, 30], ["Amortisation", 22, 22]]
    for income in (INCOME, [*SALES, charge, *PROFIT]):
        assert _table([*income, EQUIPMENT, *_totals(LEASE), *flows]).depreciation == [50, 52]
        assert _table([*income, EQUIPMENT, *_totals(LEASE), flows[0], flows[2]]).depreciation == [50, 52]


def test_the_wear_of_assets_under_an_operating_lease_is_rent() -> None:
    lines = [["Depreciation", 28, 30], ["Amortization of right-of-use assets", 22, 22]]
    income = [*SALES, EBITDA, *lines, *PROFIT]
    assert _read(EQUIPMENT, LEASED, leases=[["Operating lease liabilities", 160, 165]], income=income).depreciation == [28, 30]
    assert _read(EQUIPMENT, ["Operating lease right-of-use assets", 150, 155], leases=[], income=income).depreciation == [28, 30]


def test_the_names_of_leased_assets_are_not_those_of_a_debt() -> None:
    assert fields_named("Finance lease right-of-use assets") == fields_named("Assets under finance lease") == {"net_fixed_assets"}
    assert fields_named("Finance lease obligations") == fields_named("Lease liabilities for right-of-use assets") == {"debt"}
    assert fields_named("Operating lease right-of-use assets") == {"other_assets"}
    assert not fields_named("Operating lease right-of-use assets obtained in the year")


def test_the_value_is_that_of_the_same_company_with_one_line_for_all() -> None:
    whole = ["Property, plant and equipment", 250, 265]
    split = [*SALES, EBITDA, ["Depreciation", 28, 30], ["Depreciation on right-of-use assets", 22, 22], *PROFIT]
    values = [ModelOrchestrator().run(read.model_dump())["Base"]["dcf_results"]["price_per_share"]
              for read in (_read(whole), _read(EQUIPMENT, LEASED), _read(EQUIPMENT, LEASED, income=split))]
    assert values == [pytest.approx(values[0])] * 3
