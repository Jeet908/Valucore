"""The ERP sample and live sync use only ledger and engine figures, never filled-in values."""
from pathlib import Path

from src.workers import erp_sync_tasks as erp

SOURCE = Path(erp.__file__).read_text(encoding="utf-8")


def test_no_hard_coded_model_figures_remain():
    for invented in ("0.105", "value_per_share\": 150.0", "[500.0, 550.0, 600.0]", "[100.0]",
                     "[0.22, 0.23, 0.25]", "\"cagr\", 0.09"):
        assert invented not in SOURCE, invented


def test_engine_wacc_is_read_or_left_empty():
    assert erp._engine_wacc({"Base": {"wacc": 0.118}}) == 0.118
    assert erp._engine_wacc({"base": {"wacc": 0.09}}) == 0.09
    assert erp._engine_wacc({"Base": {}}) is None
    assert erp._engine_wacc({}) is None


def test_pain_points_get_the_ledger_and_the_engine_wacc(monkeypatch):
    calls = []
    monkeypatch.setattr(erp, "diagnose_pain_points", lambda data, **kw: calls.append((data, kw)) or [])
    ledger = {"revenue": [900.0, 1000.0], "debt": [40.0, 30.0]}
    erp._diagnose_from_ledger(ledger, {"Base": {"wacc": 0.121}})
    erp._diagnose_from_ledger(ledger, {})
    assert calls[0] == (ledger, {"wacc": 0.121})
    assert calls[1] == (ledger, {})  # no WACC is invented when the engine has none
    assert calls[0][0] is not ledger  # the ledger itself is not handed over to be changed
