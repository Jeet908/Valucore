"""Valuer assumption overrides: validation, engine effect, audit trail, report."""
import io
import json

import pytest
from docx import Document

from src.engine.assumption_overrides import AssumptionError, parse_overrides, to_payload
from src.engine.orchestrator import ModelOrchestrator
from src.ingestion.ingester import UniversalIngester
from src.portal.word_report import build_word_report
from tests.test_tally_groups import tally_xlsx  # noqa: F401  (fixture)

REASON = "Order book of Rs 40 crore signed for FY26 supports this."


def _norm(path):
    return UniversalIngester().ingest_file(str(path))


def test_value_without_reason_is_rejected():
    with pytest.raises(AssumptionError, match="reason"):
        parse_overrides([{"field": "discount_rate", "value_pct": 14, "reason": "because"}])


@pytest.mark.parametrize(
    "item, message",
    [
        ({"field": "discount_rate", "value_pct": 60, "reason": REASON}, "between"),
        ({"field": "beta", "value_pct": 1, "reason": REASON}, "Unknown"),
        ({"field": "terminal_growth", "value_pct": "abc", "reason": REASON}, "number"),
    ],
)
def test_out_of_range_unknown_and_non_numeric_are_rejected(item, message):
    with pytest.raises(AssumptionError, match=message):
        parse_overrides([item])


def test_growth_must_stay_below_discount_rate_and_fields_unique():
    with pytest.raises(AssumptionError, match="below the discount rate"):
        parse_overrides([
            {"field": "discount_rate", "value_pct": 8, "reason": REASON},
            {"field": "terminal_growth", "value_pct": 7.8, "reason": REASON},
        ])
    with pytest.raises(AssumptionError, match="only once"):
        parse_overrides([{"field": "discount_rate", "value_pct": 12, "reason": REASON}] * 2)


def test_empty_input_means_no_overrides_and_json_round_trips():
    assert parse_overrides(None) == ()
    assert parse_overrides("") == ()
    raw = [{"field": "revenue_growth", "value_pct": 12.5, "reason": REASON}]
    parsed = parse_overrides(json.dumps(raw))
    assert parsed[0].value == pytest.approx(0.125)
    assert to_payload(parsed) == raw


def test_overrides_change_the_model_and_are_logged(tally_xlsx):  # noqa: F811
    norm = _norm(tally_xlsx)
    base = ModelOrchestrator().run(norm, scenarios=["Base"], n_years=5)["Base"]
    overrides = [
        {"field": "revenue_growth", "value_pct": 12.0, "reason": REASON},
        {"field": "discount_rate", "value_pct": 14.0, "reason": "Small-company premium of 3% over listed peers."},
        {"field": "terminal_growth", "value_pct": 4.5, "reason": "Long-run nominal GDP growth for India."},
    ]
    out = ModelOrchestrator().run(norm, scenarios=["Base", "Bull", "Bear"], n_years=5, assumption_overrides=overrides)
    used = out["Base"]
    assert used["wacc"] == pytest.approx(0.14)
    assert used["drivers"].revenue_growth == pytest.approx(0.12)
    assert out["Bull"]["drivers"].revenue_growth == pytest.approx(0.15)
    assert used["model_output"].is_revenue[1] == pytest.approx(used["model_output"].is_revenue[0] * 1.12, rel=1e-6)
    assert used["dcf_results"] != base["dcf_results"]
    log = {entry["field"]: entry for entry in used["assumption_log"]}
    assert log["discount_rate"]["calibrated_pct"] == pytest.approx(base["wacc"] * 100, abs=1e-3)
    assert log["discount_rate"]["override_pct"] == pytest.approx(14.0)
    assert log["revenue_growth"]["reason"] == REASON
    assert base["assumption_log"] == []
    for scen in ("Base", "Bull", "Bear"):
        model = out[scen]["model_output"]
        for i in range(len(model.periods)):
            assert abs(model.bs_total_assets[i] - model.bs_total_liab_equity[i]) < 1e-4


def test_discount_rate_below_default_growth_fails_in_engine(tally_xlsx):  # noqa: F811
    # Default terminal growth is 5%, so a 5% discount rate breaks Gordon growth.
    with pytest.raises(AssumptionError, match="below the discount rate"):
        ModelOrchestrator().run(
            _norm(tally_xlsx), scenarios=["Base"], n_years=5,
            assumption_overrides=[{"field": "discount_rate", "value_pct": 5.0, "reason": REASON}],
        )


def test_overrides_change_the_audit_fingerprint(tally_xlsx, tmp_path):  # noqa: F811
    from src.cli import process_file

    plain = process_file(str(tally_xlsx), output_dir=str(tmp_path / "a"))
    changed = process_file(
        str(tally_xlsx), output_dir=str(tmp_path / "b"),
        assumption_overrides=[{"field": "ebitda_margin", "value_pct": 20.0, "reason": REASON}],
    )
    assert plain["provenance_ledger"].stage_3_model_solve_sha256 != changed["provenance_ledger"].stage_3_model_solve_sha256


def test_word_report_lists_valuer_judgements():
    result = {
        "company": {"name": "Sharma Precision", "currency": "INR"},
        "assumption_log": [{
            "field": "discount_rate", "label": "Discount rate (WACC)",
            "calibrated_pct": 11.2, "override_pct": 14.0, "reason": REASON,
        }],
    }
    doc = Document(io.BytesIO(build_word_report(result)))
    text = "\n".join(p.text for p in doc.paragraphs)
    cells = [c.text for t in doc.tables for row in t.rows for c in row.cells]
    assert "Valuer's judgements" in text
    assert REASON in cells and "14.00%" in cells and "11.20%" in cells
