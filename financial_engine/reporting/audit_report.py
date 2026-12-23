"""
Accounting check results as JSON and Markdown.
"""

import json
from typing import Dict, Any
from financial_engine.engine import FinancialModel


class AuditReportGenerator:
    """Writes out how the software's accounting checks came out."""

    def __init__(self, model: FinancialModel):
        self.model = model

    def to_json(self) -> str:
        cert = self.model.audit_certificate
        data = {
            "overall_status": cert.overall_status,
            "is_valid": cert.is_valid,
            "checks": [
                {
                    "name": c.name,
                    "passed": c.passed,
                    "max_discrepancy": c.max_discrepancy,
                    "tolerance": c.tolerance,
                    "details": c.details,
                }
                for c in cert.checks
            ],
            "model_metadata": {
                "name": self.model.config.metadata.name,
                "ticker": self.model.config.metadata.ticker,
                "currency": self.model.config.metadata.currency.value,
            },
            "valuation_summary": {
                "enterprise_value": self.model.enterprise_value,
                "equity_value": self.model.equity_value,
                "value_per_share": self.model.value_per_share,
                "wacc": self.model.wacc,
            }
        }
        return json.dumps(data, indent=2)

    def to_markdown(self) -> str:
        cert = self.model.audit_certificate
        lines = [
            f"# ACCOUNTING CHECKS: {self.model.config.metadata.name}",
            "",
            f"**Status:** `{cert.overall_status}`  ",
            f"**Tolerance Level:** `1e-4`  ",
            "",
            "## Results",
            "",
            "| Check | Status | Max Discrepancy | Tolerance | Details |",
            "| :--- | :---: | :---: | :---: | :--- |",
        ]
        for c in cert.checks:
            tag = "✅ PASS" if c.passed else "❌ FAIL"
            lines.append(f"| {c.name} | {tag} | `{c.max_discrepancy:.2e}` | `{c.tolerance:.2e}` | {c.details} |")

        lines.extend([
            "",
            "These are automatic checks run by the software. This is not an audit, and no auditor has examined the figures.",
        ])
        return "\n".join(lines)
