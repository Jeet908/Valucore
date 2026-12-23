"""The rates every listed company is valued on come from published, dated figures."""
from __future__ import annotations

import copy
from datetime import date

import pytest

from financial_engine.benchmarks import market_inputs as module
from financial_engine.benchmarks.market_inputs import NoPublishedRates, market_inputs
from financial_engine.core.types import Currency

# Round figures, so every expected result below can be worked out by hand.
FIGURES = {
    "mature_market_premium": {"value": 0.05, "date": "2026-12-01", "source": "Professor A", "url": "https://a.example"},
    "country_risk": {"date": "2026-07", "source": "Professor A", "url": "https://a.example/risk", "sha256": "0" * 64},
    "growth": {"date": "2026-10", "year": 2031, "source": "Fund B", "url": "https://b.example"},
    "currencies": {
        "USD": {
            "country": "the United States", "economy": "the United States",
            "government_yield": {"value": 0.05, "date": "2026-11", "source": "Bank C", "url": "https://c.example"},
            "default_spread": 0.002, "country_risk_premium": 0.003, "inflation": 0.02, "real_growth": 0.01,
        },
        "INR": {
            "country": "India", "economy": "India",
            "government_yield": {"value": 0.07, "date": "2026-12-22", "source": "Bank C", "url": "https://c.example"},
            "default_spread": 0.02, "country_risk_premium": 0.03, "inflation": 0.04, "real_growth": 0.06,
        },
        "SAR": {
            "country": "Saudi Arabia", "economy": "Saudi Arabia", "government_yield": None,
            "default_spread": 0.004, "country_risk_premium": 0.006, "inflation": 0.04, "real_growth": 0.001,
        },
        "EUR": {
            "country": "Germany", "economy": "the euro area",
            "government_yield": {"value": 0.03, "date": "2026-11", "source": "Bank C", "url": "https://c.example"},
            "default_spread": 0.0, "country_risk_premium": 0.0, "inflation": 0.01, "real_growth": 0.01,
        },
    },
}


@pytest.fixture
def figures(monkeypatch):
    chosen = copy.deepcopy(FIGURES)
    monkeypatch.setattr(module, "published_figures", lambda: chosen)
    return chosen


@pytest.mark.parametrize("currency", [c.value for c in Currency])
def test_every_currency_we_can_value_has_published_figures(currency):
    rates = market_inputs(currency)
    assert 0 < rates.risk_free_rate < 0.20
    assert 0.03 < rates.equity_risk_premium < 0.20
    assert -0.02 < rates.long_run_growth <= rates.risk_free_rate


def test_every_published_figure_names_its_source_and_date():
    data = module.published_figures()
    yields = [row["government_yield"] for row in data["currencies"].values() if row["government_yield"]]
    for source in (data["mature_market_premium"], data["country_risk"], data["growth"], *yields):
        assert source["url"].startswith("https://") and source["source"]
        assert date.fromisoformat(source["date"] if len(source["date"]) == 10 else source["date"] + "-01")
    assert len(data["country_risk"]["sha256"]) == 64


def test_the_risk_free_rate_is_the_government_yield_less_its_default_risk(figures):
    assert market_inputs("USD").risk_free_rate == 0.048
    assert market_inputs("INR").risk_free_rate == 0.05
    assert market_inputs("EUR").risk_free_rate == 0.03


def test_the_equity_premium_adds_country_risk_to_a_mature_market(figures):
    assert market_inputs("USD").equity_risk_premium == 0.053
    assert market_inputs("INR").equity_risk_premium == 0.08


def test_long_run_growth_is_the_growth_of_the_economy(figures):
    assert market_inputs("USD").long_run_growth == 0.0302  # 1.02 x 1.01 - 1


def test_growth_forever_never_passes_the_risk_free_rate(figures):
    """Prices and output in India grow about 10% together; no company can outgrow the economy forever."""
    assert market_inputs("INR").long_run_growth == 0.05


def test_without_a_local_bond_yield_the_us_rate_is_adjusted_for_inflation(figures):
    assert market_inputs("SAR").risk_free_rate == round(1.048 * 1.04 / 1.02 - 1, 4)


@pytest.mark.parametrize("currency", ["ZAR", "", None])
def test_a_currency_without_figures_is_refused_rather_than_given_us_rates(currency):
    with pytest.raises(NoPublishedRates):
        market_inputs(currency)


def test_the_notes_say_where_each_rate_came_from_and_when(figures):
    risk_free, premium, growth = market_inputs("USD", today=date(2026, 12, 23)).notes
    assert risk_free == (
        "Risk-free rate 4.80%: the 10-year government bond of the United States yielded 5.00% in November 2026 "
        "(Bank C), less 0.20% for the risk that the government does not pay (Professor A, July 2026)."
    )
    assert premium == (
        "Equity risk premium 5.30%: 5.00% for shares in a mature market on 1 December 2026, plus 0.30% for "
        "country risk in the United States, July 2026 (Professor A)."
    )
    assert growth == (
        "Long-run growth 3.02% a year: 2.0% inflation and 1.0% real growth forecast for the United States "
        "in 2031 (Fund B, October 2026)."
    )


def test_the_notes_explain_a_capped_growth_rate_and_a_dated_yield(figures):
    risk_free, _, growth = market_inputs("INR", today=date(2026, 12, 23)).notes
    assert "yielded 7.00% on 22 December 2026" in risk_free
    assert growth.startswith("Long-run growth 5.00% a year, held at the risk-free rate: ")
    assert "4.0% inflation and 6.0% real growth" in growth


def test_the_notes_say_when_no_local_yield_was_published(figures):
    risk_free = market_inputs("SAR", today=date(2026, 12, 23)).notes[0]
    assert "no published 10-year yield for Saudi Arabia" in risk_free
    assert "4.80%" in risk_free and "4.0%" in risk_free and "2.0%" in risk_free


def test_a_country_without_added_risk_is_not_described_as_risky(figures):
    risk_free, premium, growth = market_inputs("EUR", today=date(2026, 12, 23)).notes
    assert "less" not in risk_free
    assert premium.endswith("Germany adds nothing for country risk (Professor A, July 2026).")
    assert "the euro area" in growth


@pytest.mark.parametrize("today, warned", [(date(2027, 6, 30), False), (date(2027, 7, 3), True)])
def test_figures_more_than_a_year_old_carry_a_warning(figures, today, warned):
    notes = market_inputs("USD", today=today).notes
    assert any("more than a year old" in note for note in notes) is warned


def test_the_printed_parts_always_add_up_to_the_printed_rate(figures):
    row = figures["currencies"]["USD"]
    row["government_yield"]["value"], row["default_spread"] = 0.051974, 0.004772
    rates = market_inputs("USD")
    assert rates.risk_free_rate == 0.0472  # 5.20% less 0.48%, as printed
    assert "yielded 5.20%" in rates.notes[0] and "less 0.48%" in rates.notes[0]
