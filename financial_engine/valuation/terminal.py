"""
The cash flow of the first year after the forecast, which the terminal value grows forever.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EndingWorkingCapital:
    """Working capital as the forecast ends, net of other liabilities that grow with revenue.

    A company growing 10% in its last forecast year ties up (or frees) cash for 10% growth. Once it grows
    at the long-run rate it needs only enough for that, so the last year's change cannot simply be repeated.
    """

    balance: float = 0.0  # at the end of the last forecast year
    change: float = 0.0  # over that year, already deducted from its cash flow

    def next_year_cash(self, last_cash_flow: float, growth: float) -> float:
        """Everything grows at the long-run rate, working capital from its closing balance."""
        return (last_cash_flow + self.change) * (1.0 + growth) - self.balance * growth


NO_WORKING_CAPITAL = EndingWorkingCapital()
