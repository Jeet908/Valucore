"""The uploaded-accounts forecast starts from the company's own last balance sheet."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.engine.orchestrator import ModelOrchestrator

FIXTURES = Path(__file__).parent / "fixtures"


def test_first_year_deducts_only_the_change_in_working_capital():
    data = json.loads((FIXTURES / "ind_as_fixture.json").read_text(encoding="utf-8"))
    base = ModelOrchestrator().run(data, scenarios=["Base"])["Base"]
    m, latest = base["model_output"], {k: data[k][-1] for k in ("receivables", "inventory", "payables")}
    change = (m.bs_receivables[0] + m.bs_inventory[0] - m.bs_payables[0]
              - (latest["receivables"] + latest["inventory"] - latest["payables"]))
    expected = m.is_ebit[0] * (1 - m.is_tax[0] / m.is_pbt[0]) + m.is_depreciation[0] + m.cf_cfi[0] - change
    assert base["ufcf"][0] == pytest.approx(expected)


def test_missing_balances_are_zero_not_sample_figures():
    output = ModelOrchestrator().run({"revenue": [100.0, 110.0], "cogs": [60.0, 66.0], "ebitda": [20.0, 22.0],
                                      "periods": ["FY24A", "FY25A"]}, scenarios=["Base"])["Base"]["model_output"]
    assert output.bs_debt == [0.0] * 5
    assert output.is_depreciation[0] == 0.0
    assert output.bs_share_capital == [0.0] * 5
