"""
The cash flow of the first year after the forecast, which the terminal value grows forever.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class YearAfterForecast:
    """Free cash flow of the year after the forecast, at any long-run growth rate.

    A company growing 10% in its last forecast year invests for 10% growth, or lives off assets it is not
    replacing. Neither can be repeated forever, so this is one more forecast year in which sales, working
    capital and fixed assets all grow at the long-run rate.
    """

    without_growth: float  # cash flow if the company stopped growing
    per_growth: float  # added for growth of 100%, so usually more negative the more assets it needs

    def cash(self, growth: float) -> float:
        return self.without_growth + self.per_growth * growth

    @classmethod
    def growing(cls, last_cash_flow: float) -> YearAfterForecast:
        """For a caller that knows only the last cash flow: it simply grows."""
        return cls(last_cash_flow, last_cash_flow)

    @classmethod
    def after(
        cls,
        ebitda: float,
        tax_rate: float,
        depreciation_rate: float,
        fixed_assets: float,
        working_capital: float,
    ) -> YearAfterForecast:
        """From the last forecast year's EBITDA and closing balances.

        Working capital is net of other liabilities where those grow with revenue. Capital spending is the
        year's depreciation plus growth in fixed assets, so depreciation only leaves through profit.
        """
        kept = 1.0 - tax_rate
        return cls(
            without_growth=(ebitda - depreciation_rate * fixed_assets) * kept,
            per_growth=ebitda * kept - fixed_assets - working_capital,
        )
