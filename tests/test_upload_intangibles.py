"""Which lines of a file give the assets that wear out: equipment, and patents, software and other bought rights."""
from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any, List

import pandas as pd
import pytest

from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from src.ingestion.normalizer import NormalizedFinancials
from tests.made_files import FORMATS, read_file

INCOME = [["Revenue from operations", 1000, 1100], ["Cost of goods sold", 600, 660], ["EBITDA", 200, 220], ["Depreciation and amortisation expense", 50, 52],
          ["Finance costs", 5, 5], ["Profit before tax", 145, 163], ["Tax expense", 36, 41]]
EQUIPMENT, PATENTS, GOODWILL = ["Property, plant and equipment", 200, 220], ["Intangible assets", 80, 75], ["Goodwill", 40, 40]
CASH = ["Cash and cash equivalents", 50, 60]
TOTALS = [["Total assets", 500, 520], ["Borrowings", 50, 50], ["Total equity and liabilities", 500, 520]]


def _read(*assets: List[Any]) -> NormalizedFinancials:
    return UniversalIngester().ingest_dataframe(pd.DataFrame([*INCOME, *assets, CASH, *TOTALS], columns=["Particulars", "FY24", "FY25"]))


@pytest.mark.parametrize("write", FORMATS)
@pytest.mark.parametrize("assets", itertools.permutations([EQUIPMENT, PATENTS, GOODWILL]), ids=lambda lines: " ".join(name.split()[0] for name, *_ in lines))
def test_the_order_of_the_lines_does_not_matter(tmp_path: Path, write: Any, assets: Any) -> None:
    read = read_file(write(tmp_path, [["Particulars (Rs in lakhs)", "FY24", "FY25"], *INCOME, *assets, CASH, *TOTALS]))
    assert read.net_fixed_assets == [280, 295]
    assert read.other_assets == [500 - 280 - 50, 520 - 295 - 60]


@pytest.mark.parametrize("name", [
    "Intangible assets", "(b) Other intangible assets", "Intangibles", "Intangible assets, net", "Net intangible assets", "Total intangible assets",
    "Intangible fixed assets", "Intangible assets - software", "Acquired intangible assets", "Intangible assets, net of accumulated amortisation",
    "Intangible assets, less accumulated amortization", "Intangible assets (excluding goodwill)", "Intangible assets other than goodwill",
])
def test_bought_rights_wear_out_like_equipment(name: str) -> None:
    assert _read([name, 80, 75], EQUIPMENT).net_fixed_assets == [280, 295]
    assert _read([name, 80, 75]).net_fixed_assets == [80, 75]


@pytest.mark.parametrize("name", [
    "Goodwill", "Goodwill and other intangible assets", "Intangible assets including goodwill", "Goodwill & intangibles", "Intangible assets under development",
    "Other assets & intangibles", "Capital work-in-progress", "Purchase of intangible assets", "Payments for intangible assets", "Additions to intangible assets",
    "Impairment of intangible assets", "Accumulated amortisation - intangible assets", "Less: accumulated amortisation of intangible assets",
    "Intangible assets, gross", "Deferred tax liability on intangible assets", "Deferred tax on intangible assets", "Intangible assets in progress",
    "Intangible asset amortization", "Intangible asset impairment",
])
def test_what_does_not_wear_out_or_is_no_balance_is_not_added(name: str) -> None:
    for assets in ([[name, 80, 75], EQUIPMENT], [EQUIPMENT, [name, 80, 75]]):
        assert _read(*assets).net_fixed_assets == [200, 220]


@pytest.mark.parametrize("name", ["Tangible assets", "Tangible fixed assets", "Net block", "Property, plant and equipment, net", "Fixed assets", "PPE"])
def test_equipment_is_known_by_its_other_names(name: str) -> None:
    assert _read(PATENTS, [name, 200, 220]).net_fixed_assets == [280, 295]
    assert _read([name, 200, 220]).net_fixed_assets == [200, 220]


@pytest.mark.parametrize("name", ["Property, plant and equipment and intangible assets", "Net Fixed Assets (PP&E and Intangibles)", "Tangible and intangible assets"])
def test_a_line_for_both_is_the_whole(name: str) -> None:
    assert _read([name, 280, 295]).net_fixed_assets == [280, 295]
    assert _read(["Net PPE (reported)", 200, 220], [name, 280, 295]).net_fixed_assets == [280, 295]
    assert _read([name, 280, 295], EQUIPMENT, PATENTS).net_fixed_assets == [280, 295]
    assert _read(EQUIPMENT, PATENTS, [name, 280, 295]).net_fixed_assets == [280, 295]


def test_a_total_of_fixed_assets_is_not_added_to_its_parts() -> None:
    tangible, unfinished = ["Tangible assets", 200, 220], ["Capital work-in-progress", 10, 5]
    assert _read(["Fixed assets", 280, 295], tangible, PATENTS).net_fixed_assets == [280, 295]
    assert _read(tangible, PATENTS, ["Total fixed assets", 280, 295]).net_fixed_assets == [280, 295]
    assert _read(["Fixed assets", 290, 300], tangible, PATENTS, unfinished).net_fixed_assets == [280, 295]


def test_all_kinds_of_bought_rights_count_once() -> None:
    software, rights = ["Intangible assets - software", 50, 45], ["Intangible assets - licences", 30, 30]
    assert _read(EQUIPMENT, software, rights).net_fixed_assets == [280, 295]
    assert _read(EQUIPMENT, software, rights, ["Total intangible assets", 80, 75]).net_fixed_assets == [280, 295]
    assert _read(software, rights).net_fixed_assets == [80, 75]


def test_a_blank_is_nil_for_bought_rights_but_not_for_equipment() -> None:
    assert _read(EQUIPMENT, ["Intangible assets", None, 75]).net_fixed_assets == [200, 295]
    assert _read(["Property, plant and equipment", None, 220], PATENTS).net_fixed_assets == [None, 295]


def test_details_below_the_balance_sheet_are_not_added() -> None:
    rows = [*INCOME, EQUIPMENT, PATENTS, CASH, *TOTALS, ["Intangible assets - software", 50, 45], ["Intangible assets - licences", 30, 30]]
    read = UniversalIngester().ingest_dataframe(pd.DataFrame(rows, columns=["Particulars", "FY24", "FY25"]))
    assert read.net_fixed_assets == [280, 295]


def test_without_total_assets_nothing_is_counted_twice() -> None:
    read = UniversalIngester().ingest_dataframe(pd.DataFrame([*INCOME, PATENTS, EQUIPMENT, CASH], columns=["Particulars", "FY24", "FY25"]))
    assert (read.net_fixed_assets, read.other_assets) == ([280, 295], [None, None])


def test_the_value_does_not_depend_on_the_order_of_the_lines() -> None:
    first, last = (ModelOrchestrator().run(_read(*assets).model_dump())["Base"] for assets in ([PATENTS, EQUIPMENT], [EQUIPMENT, PATENTS]))
    assert first["dcf_results"]["price_per_share"] == last["dcf_results"]["price_per_share"]
    assert first["drivers"].depreciation_rate == pytest.approx(52 / ((280 + 295) / 2))
