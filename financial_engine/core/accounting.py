"""
Accounting identity checks on a solved model, and the record of how they came out.
"""

from dataclasses import dataclass, field
import math
from typing import List, Dict, Any
from financial_engine.core.exceptions import AccountingIdentityViolation

BANK_EQUITY_CHECK = "Equity grows by profit less payouts in every forecast year"
CHECK_TOLERANCE = 1e-4


def difference_text(difference: float) -> str:
    """Two decimals, or four for a small difference that fails a check, which would otherwise read 0.00."""
    return f"{difference:,.4f}" if CHECK_TOLERANCE <= difference < 0.005 else f"{difference:,.2f}"


@dataclass
class AuditCheckItem:
    name: str
    passed: bool
    max_discrepancy: float
    tolerance: float
    details: str


@dataclass
class AuditCertificate:
    is_valid: bool
    checks: List[AuditCheckItem] = field(default_factory=list)
    overall_status: str = "PASSED"

    def summary(self) -> str:
        lines = [
            "=" * 60,
            "ACCOUNTING CHECKS (run by the software, not an audit)",
            "=" * 60,
            f"Overall Status: {self.overall_status}",
            "-" * 60,
        ]
        for c in self.checks:
            mark = "[PASS]" if c.passed else "[FAIL]"
            lines.append(f"{mark} {c.name:<35} Max Err: {c.max_discrepancy:.6e} (Tol: {c.tolerance:.6e})")
            if not c.passed:
                lines.append(f"     Details: {c.details}")
        lines.append("=" * 60)
        return "\n".join(lines)


class AccountingVerifier:
    """Verifies all structural accounting identities across all years."""

    def __init__(self, tolerance: float = CHECK_TOLERANCE):
        self.tolerance = tolerance

    @staticmethod
    def _error(value: float) -> float:
        """Treat sub-picounit floating-point residue as exact arithmetic zero."""
        error = abs(value)
        return 0.0 if math.isclose(error, 0.0, rel_tol=0.0, abs_tol=1e-10) else error

    def _check(self, name: str, differences: List[float], measured: str) -> AuditCheckItem:
        """One check as it came out. With nothing to compare it did not run, so it does not pass."""
        largest = max(differences, default=0.0)
        return AuditCheckItem(
            name=name,
            passed=bool(differences) and largest <= self.tolerance,
            max_discrepancy=largest,
            tolerance=self.tolerance,
            details=f"{measured} {largest}" if differences else "Not checked: nothing to compare",
        )

    def verify_all(self, model_data: Dict[str, Any]) -> AuditCertificate:
        checks: List[AuditCheckItem] = []

        # 1. Balance Sheet Identity: Total Assets == Total Liabilities + Equity
        assets = model_data.get("bs_total_assets", [])
        liab_equity = model_data.get("bs_total_liab_equity", [])
        bs_diffs = [self._error(a - le) for a, le in zip(assets, liab_equity)]
        checks.append(self._check("Balance Sheet Balance Identity", bs_diffs, f"Max difference across {len(bs_diffs)} periods"))

        # 2. Cash Reconciliation: Ending Cash - Opening Cash == Net Change in Cash
        opening_cash = model_data.get("cf_opening_cash", [])
        closing_cash = model_data.get("cf_closing_cash", [])
        net_cf = model_data.get("cf_net_change", [])
        cf_diffs = []
        for i in range(len(net_cf)):
            expected_close = opening_cash[i] + net_cf[i]
            cf_diffs.append(self._error(closing_cash[i] - expected_close))
        checks.append(self._check("Cash Flow Roll-Forward Identity", cf_diffs, "Max cash roll error"))

        # 3. Retained Earnings Roll-Forward: Closing RE == Opening RE + PAT - Dividends
        re_open = model_data.get("re_opening", [])
        re_close = model_data.get("re_closing", [])
        pat = model_data.get("pat", [])
        dividends = model_data.get("dividends", [])
        re_diffs = []
        for i in range(len(re_close)):
            expected_re = re_open[i] + pat[i] - dividends[i]
            re_diffs.append(self._error(re_close[i] - expected_re))
        checks.append(self._check("Retained Earnings Roll-Forward", re_diffs, "Max retained earnings discrepancy"))

        # 4. Net Fixed Assets Roll-Forward: Closing NB == Opening NB + Capex - Depr
        nb_open = model_data.get("nb_opening", [])
        nb_close = model_data.get("nb_closing", [])
        capex = model_data.get("capex", [])
        depr = model_data.get("depreciation", [])
        fa_diffs = []
        for i in range(len(nb_close)):
            expected_nb = nb_open[i] + capex[i] - depr[i]
            fa_diffs.append(self._error(nb_close[i] - expected_nb))
        checks.append(self._check("Fixed Assets Net Block Roll-Forward", fa_diffs, "Max fixed assets roll error"))

        # 5. Debt Roll-Forward: Closing Debt == Opening Debt - Repayment
        debt_open = model_data.get("debt_opening", [])
        debt_close = model_data.get("debt_closing", [])
        repayment = model_data.get("debt_repayment", [])
        debt_diffs = []
        for i in range(len(debt_close)):
            expected_debt = debt_open[i] - repayment[i]
            debt_diffs.append(self._error(debt_close[i] - expected_debt))
        checks.append(self._check("Debt Amortization Roll-Forward", debt_diffs, "Max debt roll discrepancy"))

        # 6. Working Capital Roll-Forward: Change in NWC == NWC_t - NWC_t-1
        nwc = model_data.get("nwc", [])
        delta_nwc = model_data.get("delta_nwc", [])
        nwc_diffs = []
        # delta_nwc is defined for indices 1 to len(nwc)-1
        for i in range(1, len(nwc)):
            if i - 1 < len(delta_nwc):
                diff = self._error((nwc[i] - nwc[i - 1]) - delta_nwc[i - 1])
                nwc_diffs.append(diff)
        checks.append(self._check("Working Capital Change Reconciliation", nwc_diffs, "Max NWC change discrepancy"))

        return self._certificate(checks)

    def verify_bank(self, model_data: Dict[str, Any]) -> AuditCertificate:
        """The one check that means something for a bank: its planned equity against profit less payouts.

        A bank is valued on its equity, so its loans, deposits and cash are not modelled. The checks above would
        compare nothing with nothing, or equity with itself, and pass.
        """
        planned, earned = model_data["nb_closing"], model_data["re_closing"]
        differences = [self._error(plan - result) for plan, result in zip(planned, earned)]
        return self._certificate([self._check(BANK_EQUITY_CHECK, differences, "Max difference in forecast equity")])

    @staticmethod
    def _certificate(checks: List[AuditCheckItem]) -> AuditCertificate:
        all_passed = all(c.passed for c in checks)
        return AuditCertificate(
            is_valid=all_passed,
            checks=checks,
            overall_status="PASSED" if all_passed else "FAILED"
        )


@dataclass
class RegionalRuleConfig:
    region: str
    standard: str
    currency: str
    currency_symbol: str
    revenue_standard: str
    lease_standard: str
    rd_treatment: str
    fiscal_year_end_month: int
    taxonomy: str
    scaling: str
    zakat_applicable: bool = False
    statutory_reserves_required: bool = False


class RegionalAccountingRulebook:
    """
    Deterministic Regional Accounting Rulebook adapter that automatically
    detects and enforces jurisdiction-specific accounting standards.
    """

    RULES: Dict[str, RegionalRuleConfig] = {
        "US": RegionalRuleConfig(
            region="United States",
            standard="US GAAP",
            currency="USD",
            currency_symbol="$",
            revenue_standard="ASC 606",
            lease_standard="ASC 842 (Operating vs Finance Lease)",
            rd_treatment="ASC 730 (Immediate Expensing)",
            fiscal_year_end_month=12,
            taxonomy="US-GAAP-2023",
            scaling="Millions",
            zakat_applicable=False,
            statutory_reserves_required=False,
        ),
        "IN": RegionalRuleConfig(
            region="India",
            standard="Ind AS",
            currency="INR",
            currency_symbol="₹",
            revenue_standard="Ind AS 115",
            lease_standard="Ind AS 116 (Right-of-Use Asset Capitalization)",
            rd_treatment="Ind AS 38 (Capitalize Development Costs if Feasible)",
            fiscal_year_end_month=3,
            taxonomy="MCA Schedule III Division II",
            scaling="Crores",
            zakat_applicable=False,
            statutory_reserves_required=True,
        ),
        "EU": RegionalRuleConfig(
            region="European Union & UK",
            standard="IFRS / IASB",
            currency="EUR",
            currency_symbol="€",
            revenue_standard="IFRS 15",
            lease_standard="IFRS 16 (Single On-Balance-Sheet Model)",
            rd_treatment="IAS 38 (Capitalize Development Costs if Feasible)",
            fiscal_year_end_month=12,
            taxonomy="IFRS-2023",
            scaling="Millions",
            zakat_applicable=False,
            statutory_reserves_required=False,
        ),
        "APAC": RegionalRuleConfig(
            region="Japan & APAC",
            standard="J-GAAP / SFRS(I)",
            currency="JPY",
            currency_symbol="¥",
            revenue_standard="ASBJ Statement No. 29",
            lease_standard="J-GAAP Lease Capitalization",
            rd_treatment="Expensed with Statutory Reserve Amortization",
            fiscal_year_end_month=3,
            taxonomy="EDINET / SFRS",
            scaling="Billions",
            zakat_applicable=False,
            statutory_reserves_required=True,
        ),
        "GCC": RegionalRuleConfig(
            region="Middle East / GCC",
            standard="IFRS + Zakat",
            currency="AED",
            currency_symbol="AED",
            revenue_standard="IFRS 15",
            lease_standard="IFRS 16",
            rd_treatment="IAS 38",
            fiscal_year_end_month=12,
            taxonomy="GCC IFRS + Zakat Guidelines",
            scaling="Millions",
            zakat_applicable=True,
            statutory_reserves_required=True,
        ),
    }

    @classmethod
    def detect_jurisdiction(cls, currency: str = "INR", exchange: str = "") -> RegionalRuleConfig:
        curr = (currency or "").upper()
        exch = (exchange or "").upper()
        if curr in ("USD", "$") or exch in ("NYSE", "NASDAQ", "AMEX"):
            return cls.RULES["US"]
        elif curr in ("INR", "RS", "₹") or exch in ("NSE", "BSE"):
            return cls.RULES["IN"]
        elif curr in ("EUR", "GBP", "£", "€") or exch in ("LSE", "EURONEXT", "DAX", "FTSE"):
            return cls.RULES["EU"]
        elif curr in ("JPY", "SGD", "HKD", "AUD", "¥") or exch in ("TSE", "SGX", "HKEX", "ASX"):
            return cls.RULES["APAC"]
        elif curr in ("AED", "SAR", "QAR", "KWD") or exch in ("DFM", "ADX", "TADAWUL"):
            return cls.RULES["GCC"]
        return cls.RULES["US"]

