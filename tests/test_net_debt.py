"""Equity value must bridge from EV with net debt on the valuation date (last actual balance sheet)."""
import pytest

from src.engine.orchestrator import ModelOrchestrator, valuation_date_net_debt


def _hist(debt: float, cash: float) -> dict:
    return {
        "periods": ["FY23", "FY24", "FY25"],
        "revenue": [1200.0, 1380.0, 1560.0],
        "cogs": [750.0, 850.0, 945.0],
        "ebitda": [240.0, 295.0, 355.0],
        "depreciation": [40.0, 45.0, 50.0],
        "interest": [30.0, 28.0, 25.0],
        "tax": [42.0, 55.0, 71.0],
        "pat": [128.0, 167.0, 214.0],
        "cash": [60.0, 113.0, cash],
        "receivables": [220.0, 260.0, 300.0],
        "inventory": [160.0, 185.0, 210.0],
        "net_fixed_assets": [380.0, 410.0, 440.0],
        "payables": [150.0, 170.0, 185.0],
        "debt": [260.0, 230.0, debt],
        "share_capital": [100.0, 100.0, 100.0],
        "retained_earnings": [300.0, 467.0, 681.0],
    }


def test_net_debt_uses_last_actual_balance_sheet():
    assert valuation_date_net_debt({"debt": [260.0, 200.0], "cash": [60.0, 213.0]}) == pytest.approx(-13.0)


def test_net_debt_is_zero_when_balance_sheet_is_missing():
    assert valuation_date_net_debt({}) == 0.0


def test_blank_latest_balance_is_not_read_as_zero():
    # Debt blank in the latest year: use 500 from the year before, not 0 (which would invent net cash).
    assert valuation_date_net_debt({"debt": [500.0, None], "cash": [100.0, 100.0]}) == pytest.approx(400.0)
    assert valuation_date_net_debt({"debt": [200.0, 200.0], "cash": [80.0, None]}) == pytest.approx(120.0)


def test_net_cash_adds_to_equity_value():
    out = ModelOrchestrator().run(_hist(debt=200.0, cash=213.0), scenarios=["Base"], n_years=5)
    dcf = out["Base"]["dcf_results"]
    assert dcf["net_debt"] == pytest.approx(-13.0)
    assert dcf["equity_value"] == pytest.approx(dcf["enterprise_value"] + 13.0)


def test_net_debt_reduces_equity_value():
    out = ModelOrchestrator().run(_hist(debt=500.0, cash=100.0), scenarios=["Base"], n_years=5)
    dcf = out["Base"]["dcf_results"]
    assert dcf["net_debt"] == pytest.approx(400.0)
    assert dcf["equity_value"] == pytest.approx(dcf["enterprise_value"] - 400.0)
