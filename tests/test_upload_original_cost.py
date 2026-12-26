"""Equipment and intangibles that a file gives at their original cost, less the depreciation so far: the net figure is what counts."""
from __future__ import annotations

from pathlib import Path
from typing import Any, List

import pandas as pd
import pytest

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials
from src.ingestion.original_cost import at_net_figures
from tests.made_files import FORMATS, read_file

INCOME = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660], ["EBITDA", 200, 220], ["Depreciation and amortisation expense", 50, 52],
          ["Finance costs", 5, 5], ["Profit before tax", 145, 163], ["Tax expense", 36, 41]]
CASH = ["Cash and cash equivalents", 50, 60]
TOTALS = [["Total assets", 500, 520], ["Borrowings", 50, 50], ["Total equity and liabilities", 500, 520]]
NAME = "Property, plant and equipment"
COST, WORN, NET = [NAME, 500, 560], ["Less: accumulated depreciation", 300, 340], [f"{NAME}, net", 200, 220]
RIGHTS, WRITTEN_OFF, RIGHTS_NET = ["Intangible assets", 100, 105], ["Less: accumulated amortisation", 20, 30], ["Net intangible assets", 80, 75]


def _rows(*assets: List[Any], income_first: bool = True) -> List[List[Any]]:
    sheet = [*assets, CASH, *TOTALS]
    return [*INCOME, *sheet] if income_first else [*sheet, *INCOME]


def _read(*assets: List[Any], income_first: bool = True) -> NormalizedFinancials:
    return UniversalIngester().ingest_dataframe(pd.DataFrame(_rows(*assets, income_first=income_first), columns=["Particulars", "FY24", "FY25"]))


@pytest.mark.parametrize("write", FORMATS)
def test_the_net_figure_is_read_from_a_file(tmp_path: Path, write: Any) -> None:
    read = read_file(write(tmp_path, [["Particulars (Rs in lakhs)", "FY24", "FY25"], *_rows(COST, WORN, NET)]))
    assert (read.net_fixed_assets, read.other_assets, read.depreciation) == ([200, 220], [250, 240], [50, 52])


@pytest.mark.parametrize("name", [NAME, f"{NAME}, gross", f"{NAME}, at cost", "Property and equipment", "Total property and equipment", "Gross fixed assets",
                                  "Fixed assets at original cost", "Tangible assets", "Gross block", "Plant and machinery"])
def test_the_original_cost_is_not_the_net_figure(name: str) -> None:
    cost = [name, 500, 560]
    assert _read(cost, WORN, NET).net_fixed_assets == [200, 220]
    assert _read(cost, WORN).net_fixed_assets == [200, 220]


@pytest.mark.parametrize("name", ["Less: accumulated depreciation", "Accumulated depreciation", "Less accumulated depreciation and amortization", "(-) Accumulated depreciation",
                                  "Accum. depreciation", "Less: Acc. Depn.", "Less: provision for depreciation", "Less: Depreciation to date"])
def test_the_depreciation_so_far_is_taken_off_with_or_without_a_minus(name: str) -> None:
    for sign in (1, -1):
        worn = [name, 300 * sign, 340 * sign]
        assert _read(COST, worn, NET).net_fixed_assets == [200, 220]
        assert _read(COST, worn).net_fixed_assets == [200, 220]


@pytest.mark.parametrize("name", [f"{NAME}, net", "Net property, plant and equipment", "Property and equipment, net", "Net fixed assets", "Net block", "Net", "Total", "Net book value",
                                  "Net carrying amount", "Written down value", "Fixed assets"])
def test_the_net_figure_is_known_by_its_names(name: str) -> None:
    for worn in (WORN, ["Less: Depreciation", 300, 340], ["Depreciation", 300, 340]):
        assert _read(COST, worn, [name, 200, 220]).net_fixed_assets == [200, 220]


@pytest.mark.parametrize("name", ["Property and equipment, net of accumulated depreciation of $68,251 and $76,421", f"{NAME}, at cost, less accumulated depreciation of 300",
                                  "Property & equipment, net", "Property, plant, and equipment, net", f"{NAME} (net of accumulated depreciation)", f"{NAME} after accumulated depreciation"])
def test_one_line_that_says_what_was_taken_off_is_the_net_figure(name: str) -> None:
    assert _read([name, 200, 220]).net_fixed_assets == [200, 220]
    assert _read([name, 200, 220], ["Intangible assets, net of accumulated amortization of $25", 80, 75]).net_fixed_assets == [280, 295]


def test_depreciation_told_beside_a_net_figure_is_not_taken_off_again() -> None:
    for assets in ([NET, WORN], [NET, COST, WORN], [["Net block", 200, 220], WORN], [COST, WORN, NET, WORN]):
        assert _read(*assets).net_fixed_assets == [200, 220]


def test_kinds_of_equipment_are_added_before_the_depreciation_is_taken_off() -> None:
    kinds = [["Land", 10, 10], ["Buildings", 100, 110], ["Machinery and equipment", 390, 440]]
    assert _read(*kinds, WORN).net_fixed_assets == [200, 220]
    assert _read(*kinds, ["Total property and equipment", 500, 560], WORN, ["Property and equipment, net", 200, 220]).net_fixed_assets == [200, 220]
    assert _read(*kinds, ["Total", 500, 560], WORN).net_fixed_assets == [200, 220]
    assert _read(kinds[0], COST, WORN, NET).net_fixed_assets == [200, 220]


def test_each_kind_may_have_its_own_depreciation() -> None:
    vans, vans_worn = ["Vehicles", 100, 110], ["Accumulated depreciation - vehicles", -60, -70]
    tools, tools_worn = ["Machinery", 400, 450], ["Accumulated depreciation - machinery", -240, -270]
    assert _read(vans, vans_worn, tools, tools_worn).net_fixed_assets == [200, 220]
    assert _read(vans, vans_worn, ["Net", 40, 40], tools, tools_worn, ["Net", 160, 180], ["Total fixed assets", 200, 220]).net_fixed_assets == [200, 220]


def test_intangibles_are_counted_at_their_net_figure() -> None:
    assert _read(NET, RIGHTS, WRITTEN_OFF, RIGHTS_NET).net_fixed_assets == [280, 295]
    assert _read(NET, RIGHTS, WRITTEN_OFF).net_fixed_assets == [280, 295]
    assert _read(NET, ["Intangible assets, gross", 100, 105], WRITTEN_OFF).net_fixed_assets == [280, 295]
    assert _read(COST, WORN, NET, RIGHTS, WRITTEN_OFF, RIGHTS_NET).net_fixed_assets == [280, 295]
    assert _read(RIGHTS, WRITTEN_OFF, COST, WORN).net_fixed_assets == [280, 295]


def test_the_net_figure_of_intangibles_does_not_stand_for_the_equipment() -> None:
    assert _read(COST, WORN, RIGHTS_NET).net_fixed_assets == [280, 295]
    licences, software = ["Intangible assets - licences", 30, 30], ["Intangible assets - software, net", 50, 45]
    assert _read(COST, WORN, NET, licences, software).net_fixed_assets == [280, 295]


def test_one_depreciation_for_equipment_and_intangibles() -> None:
    worn = ["Less: accumulated depreciation and amortisation", 320, 370]
    assert _read(COST, RIGHTS, worn).net_fixed_assets == [280, 295]
    assert _read(COST, RIGHTS, worn, ["Net fixed assets", 280, 295]).net_fixed_assets == [280, 295]
    assert _read(COST, RIGHTS, worn, ["Capital work-in-progress", 10, 5], ["Total fixed assets", 290, 300]).net_fixed_assets == [280, 295]


def test_goodwill_and_unfinished_assets_stay_out() -> None:
    goodwill, unfinished = ["Goodwill", 40, 40], ["Capital work-in-progress", 10, 5]
    assert _read(COST, WORN, goodwill, ["Intangible assets", 80, 75]).net_fixed_assets == [280, 295]
    assert _read(COST, WORN, NET, unfinished, ["Total fixed assets", 210, 225]).net_fixed_assets == [200, 220]
    assert _read([f"{NAME}, gross", 500, 560], unfinished, WORN, NET).net_fixed_assets == [200, 220]
    for name in ("Goodwill and other intangible assets", "Buildings in progress", "Property, plant and equipment under construction", "Intangible assets under development"):
        assert _read(COST, WORN, [name, 40, 40]).net_fixed_assets == [200, 220]


def test_the_stated_net_figure_counts_where_more_was_taken_off() -> None:
    assert _read(COST, WORN, ["Less: impairment", 5, 5], ["Net fixed assets", 195, 215]).net_fixed_assets == [195, 215]
    assert _read(COST, WORN, ["Less: impairment", 5, 5]).net_fixed_assets == [195, 215]
    assert _read(COST, WORN, ["Net fixed assets", 190, 211]).net_fixed_assets == [190, 211]
    assert _read([NAME, 500.4, 560.4], ["Less: accumulated depreciation", 300.2, 340.2], ["Total", 200.1, 220.3]).net_fixed_assets == [200.1, 220.3]


def test_the_total_of_something_else_ends_the_group() -> None:
    assert _read(COST, WORN, ["Total", 900, 950]).net_fixed_assets == [200, 220]
    assert _read(COST, WORN, ["Total", 900, 950], RIGHTS, WRITTEN_OFF).net_fixed_assets == [280, 295]
    read = _read(["Vehicles", 100, 110], ["Less: accumulated depreciation", 60, 70], ["Total", 900, 950], ["Land", 7, 7], ["Buildings", 9, 9])
    assert read.net_fixed_assets == [40, 40]


def test_a_file_may_end_with_its_equipment() -> None:
    for assets in ([COST, WORN, NET], [COST, WORN]):
        read = UniversalIngester().ingest_dataframe(pd.DataFrame([*INCOME, CASH, *assets], columns=["Particulars", "FY24", "FY25"]))
        assert (read.net_fixed_assets, read.cash) == ([200, 220], [50, 60])


def test_other_intangibles_are_added_to_a_figure_for_both() -> None:
    worn = ["Less: accumulated depreciation and amortisation", 320, 370]
    assert _read(COST, RIGHTS, worn, ["Goodwill", 40, 40], ["Other intangible assets", 10, 10]).net_fixed_assets == [290, 305]


def test_a_year_without_an_amount() -> None:
    assert _read(COST, ["Less: accumulated depreciation", None, 340]).net_fixed_assets == [500, 220]
    assert _read([NAME, None, 560], WORN).net_fixed_assets == [None, 220]


@pytest.mark.parametrize("name", ["Less: Depreciation", "Depreciation", "Less: provision for depreciation"])
def test_the_depreciation_so_far_is_not_the_charge_for_the_year(name: str) -> None:
    read = _read(["Gross block", 500, 560], [name, 300, 340], ["Net block", 200, 220], income_first=False)
    assert (read.net_fixed_assets, read.depreciation) == ([200, 220], [50, 52])


@pytest.mark.parametrize("name", ["Less: Depreciation", "Depreciation", "Depreciation and amortisation", "Provision for depreciation"])
def test_a_file_without_a_charge_for_the_year_is_given_none(name: str) -> None:
    rows = [INCOME[0], ["Gross block", 500, 560], [name, 300, 340], ["Net block", 200, 220], CASH, *TOTALS]
    read = UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))
    assert (read.depreciation, read.tax) == ([None, None], [None, None])
    assert _read(*rows[1:3]).net_fixed_assets == [200, 220]


def test_lines_without_depreciation_so_far_stay_as_they_are() -> None:
    rows = [("land", [10, 10]), ("buildings", [90, 90]), ("total", [100, 100]), ("fixed assets", [280, 295]), ("tangible assets", [200, 220]), ("intangible assets", [80, 75])]
    assert at_net_figures(rows) == rows


def test_the_charge_for_the_year_is_not_taken_off_the_equipment() -> None:
    for name in ("Depreciation", "Less: Depreciation", "Depreciation expense"):
        read = UniversalIngester().ingest_dataframe(pd.DataFrame(
            [*INCOME[:3], ["Fixed assets", 200, 220], [name, 50, 52], CASH, *TOTALS], columns=["Particulars", "FY24", "FY25"]))
        assert (read.net_fixed_assets, read.depreciation) == ([200, 220], [50, 52])


def test_other_lines_above_depreciation_are_left_alone() -> None:
    rows = [["Revenue from operations", 1000, 1100], ["Vehicle expenses", 60, 60], ["Provision for depreciation", 50, 52], ["Operating profit", 145, 163], NET, CASH, *TOTALS]
    read = UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))
    assert (read.net_fixed_assets, read.depreciation, read.ebit) == ([200, 220], [50, 52], [145, 163])


def test_the_write_offs_of_intangibles_are_not_taken_off_the_equipment() -> None:
    for name in ("Accumulated amortisation - intangible assets", "Less: accumulated amortisation"):
        assert _read([NAME, 200, 220], [name, 80, 75]).net_fixed_assets == [200, 220]


def test_numbered_lines_are_known_by_their_names() -> None:
    for net in ([200, 220], [195, 215]):
        assert _read([f"(a) {NAME}", 500, 560], ["(b) Less: accumulated depreciation", 300, 340], ["(c) Net", *net]).net_fixed_assets == net


def test_more_depreciation_than_cost_is_no_net_figure() -> None:
    assert _read([NAME, 200, 220], WORN).net_fixed_assets == [200, 220]


def test_costs_of_equipment_are_not_the_equipment() -> None:
    for name in ("Repairs to property and equipment", "Rent of property, plant and equipment", "Insurance of fixed assets"):
        rows = [*INCOME[:2], [name, 20, 20], *INCOME[2:], NET, CASH, *TOTALS]
        assert UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"])).net_fixed_assets == [200, 220]


def test_a_trial_balance_gives_the_depreciation_as_a_credit() -> None:
    accounts = [("Sales", 0, 1100), ("Cost of goods sold", 660, 0), ("Cash", 60, 0), ("Office equipment", 100, 0), ("Vehicles", 460, 0), ("Accumulated depreciation", 0, 340),
                ("Accounts payable", 0, 40), ("Retained earnings", 0, 100)]
    assert UniversalIngester().ingest_dataframe(pd.DataFrame(accounts, columns=["Account Name", "Debit", "Credit"])).net_fixed_assets == [220]


def test_depreciation_so_far_is_no_unknown_cost() -> None:
    rows = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660], ["Salaries", 200, 220], COST, WORN, NET, CASH, *TOTALS]
    assert UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"])).operating_costs == [200, 220]


def test_the_value_is_the_same_however_the_net_figure_is_given() -> None:
    prices = [ModelOrchestrator().run(_read(*assets).model_dump())["Base"]["dcf_results"]["price_per_share"] for assets in ([NET], [COST, WORN, NET], [COST, WORN])]
    assert prices[0] == prices[1] == prices[2]
