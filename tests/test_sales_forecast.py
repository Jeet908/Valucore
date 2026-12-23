"""Sales growth moves from the company's own average to the long-run growth, and every report says how it was set."""
from __future__ import annotations

from typing import List

import pytest

from src.ingestion.live_web_scraper import split_filing
from src.ingestion.sales_forecast import forecast_sales_growth
from tests.test_live_data_fallback import _real
from tests.test_rate_sources import _settings

LONG_RUN = 0.04


def _sales(*growth: float) -> List[float]:
    sales = [100.0]
    for rate in growth:
        sales = [*sales, sales[-1] * (1.0 + rate)]
    return sales


@pytest.mark.parametrize("own", [-0.08, 0.0, 0.02, 0.04, 0.042, 0.05, 0.06, 0.2, 0.9])
def test_growth_never_jumps_up_when_the_forecast_ends(own):
    path, _ = forecast_sales_growth(_sales(own, own, own), LONG_RUN)
    assert path[-1] >= LONG_RUN
    assert path in (sorted(path), sorted(path, reverse=True))  # it moves one way only


def test_a_fast_grower_slows_from_its_own_average():
    path, note = forecast_sales_growth(_sales(0.10, 0.20), LONG_RUN)
    assert path == [0.1425, 0.132, 0.12, 0.108, 0.0975]
    assert note == ("Sales growth 14.25% in the first year, slowing to 9.75% in the fifth: sales grew 15.0% a year on average "
                    "over the last 2 years. How fast growth changes is our assumption, not a published figure.")


def test_growth_slows_no_further_than_the_long_run_growth():
    path, note = forecast_sales_growth(_sales(0.05, 0.05), LONG_RUN)
    assert path == [0.0475, 0.044, 0.04, 0.04, 0.04]
    assert "slowing to 4.00% in the fifth" in note


def test_a_very_fast_grower_starts_from_the_highest_growth_we_assume():
    path, note = forecast_sales_growth(_sales(0.9), LONG_RUN)
    assert path[0] == pytest.approx(0.35 * 0.95)
    assert "sales grew 90.0% in the last year, and we start from no more than 35%." in note


def test_a_slow_company_catches_up_with_the_long_run_growth_in_equal_steps():
    path, note = forecast_sales_growth(_sales(0.02, 0.02), LONG_RUN)
    assert path == [0.02, 0.025, 0.03, 0.035, 0.04]
    assert note.startswith("Sales growth 2.00% in the first year, rising to 4.00% in the fifth: sales grew 2.0% a year on average "
                           "over the last 2 years, less than the long-run growth above, and we assume they catch up with it.")


def test_shrinking_sales_are_taken_to_stand_still_first():
    path, note = forecast_sales_growth(_sales(-0.10, 0.02), LONG_RUN)
    assert path == [0.0, 0.01, 0.02, 0.03, 0.04]
    assert "sales fell 4.0% a year on average over the last 2 years, and we assume they stop falling and catch up with" in note


def test_a_company_already_near_the_long_run_growth_is_not_said_to_slow():
    path, note = forecast_sales_growth(_sales(0.041, 0.041), LONG_RUN)
    assert path == [LONG_RUN] * 5
    assert note.startswith("Sales growth 4.00% a year: sales grew 4.1% a year on average over the last 2 years, close to the long-run")


def test_sales_reported_for_one_year_only_are_refused():
    with pytest.raises(ValueError, match="two positive-revenue periods"):
        forecast_sales_growth([100.0], LONG_RUN)


@pytest.mark.parametrize("currency", ["USD", "INR", "CHF"])
def test_a_listed_company_ends_its_forecast_at_the_growth_of_its_own_economy(currency):
    """One lowest growth for every country would be fast in Switzerland and slower than prices in India."""
    filing = split_filing(_real()["historicals"])
    settings = _settings(currency, historicals={**filing, "revenue": [filing["revenue"][-1]] * len(filing["revenue"])})
    path, long_run = settings["assumptions"]["revenue_growth"], settings["valuation_inputs"]["terminal_growth_rate"]
    assert (path[0], path[-1]) == (0.0, long_run)
    note = next(note for note in settings["metadata"]["notes"] if note.startswith("Sales growth"))
    assert f"rising to {long_run:.2%} in the fifth: sales grew 0.0% a year" in note
