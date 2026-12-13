from src.workers.upload_memo import build_upload_memo

PREVIEW = {
    "ev_base": 4749.61, "ev_bear": 3564.12, "ev_bull": 5796.80, "equity_base": 4762.61,
    "price_per_share": 476.26, "revenue": 1778.67, "ebitda": 382.14, "pat": 227.99, "cagr": 0.14,
    "audit_passed": True,
    "quant_review": {"anomalies": [{"severity": "MEDIUM", "title": "Terminal Value Concentration",
                                    "metric": "PV(TV) = 81.1% of Enterprise Value", "recommendation": "Cross-check."}]},
}


def test_memo_states_conclusion_range_and_net_cash_bridge():
    memo = build_upload_memo("Sharma Precision", "INR", PREVIEW)
    assert "INR 476.26" in memo
    assert "INR 3,564.12 (bear) to INR 5,796.80 (bull)" in memo
    assert "| Add: net cash | INR 13.00 |" in memo
    assert "passed" in memo and "Terminal Value Concentration" in memo


def test_memo_shows_net_debt_and_failed_audit():
    memo = build_upload_memo("X", "USD", {"ev_base": 100, "equity_base": 60, "audit_passed": False})
    assert "| Less: net debt | USD 40.00 |" in memo
    assert "FAILED" in memo
    assert "nothing flagged" in memo


def test_memo_tolerates_missing_and_bad_values():
    memo = build_upload_memo("X", "INR", {"revenue": "n/a"})
    assert "Revenue: INR 0.00" in memo
