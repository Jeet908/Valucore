"""
Comparable Company Analysis (Trading Comps) Valuation Engine.
"""

from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional


@dataclass
class PeerCompany:
    name: str
    ticker: str
    market_cap: float
    enterprise_value: float
    revenue: float
    ebitda: float
    net_income: float
    ev_revenue: float = 0.0
    ev_ebitda: float = 0.0
    p_e: float = 0.0

    def __post_init__(self):
        if self.revenue > 0:
            self.ev_revenue = self.enterprise_value / self.revenue
        if self.ebitda > 0:
            self.ev_ebitda = self.enterprise_value / self.ebitda
        if self.net_income > 0:
            self.p_e = self.market_cap / self.net_income


@dataclass
class MultiplesSummary:
    min_val: float
    pct_25: float
    median: float
    mean: float
    pct_75: float
    max_val: float


@dataclass
class CompsResult:
    peers: List[PeerCompany]
    ev_ebitda_stats: MultiplesSummary
    p_e_stats: MultiplesSummary
    ev_revenue_stats: MultiplesSummary
    # None when basis is "unavailable": no sourced multiple means no valuation, not 0.
    implied_ev_median: Optional[float]
    implied_equity_median: Optional[float]
    implied_price_per_share: Optional[float]
    # Where the multiples came from: "peers" (supplied peer set), "industry" (Damodaran
    # industry aggregate) or "unavailable" (no sourced multiple, so no comps value).
    basis: str = "peers"
    basis_note: str = ""


def _calc_stats(values: List[float]) -> MultiplesSummary:
    if not values:
        return MultiplesSummary(0, 0, 0, 0, 0, 0)
    s = sorted(values)
    n = len(s)
    mean_val = sum(s) / n
    min_val = s[0]
    max_val = s[-1]

    def _percentile(data, p):
        k = (len(data) - 1) * p
        f = int(k)
        c = f + 1
        if c < len(data):
            return data[f] + (k - f) * (data[c] - data[f])
        return data[f]

    return MultiplesSummary(
        min_val=min_val,
        pct_25=_percentile(s, 0.25),
        median=_percentile(s, 0.50),
        mean=mean_val,
        pct_75=_percentile(s, 0.75),
        max_val=max_val,
    )


def run_comps_analysis(
    target_ebitda: float,
    target_net_income: float,
    target_revenue: float,
    target_net_debt: float,
    shares_outstanding: float,
    custom_peers: Optional[List[PeerCompany]] = None,
    region: Optional[str] = None,
    sector: Optional[str] = None,
) -> CompsResult:
    """
    Comparable multiples valuation. Uses the supplied peer set when there is one;
    otherwise Damodaran's published industry EV/EBITDA for the region and sector.
    With neither, the result is empty (basis "unavailable") rather than invented.
    """
    peers = list(custom_peers or [])
    if not peers:
        return _industry_comps(target_ebitda, target_net_debt, shares_outstanding, region, sector)

    ev_ebitda_stats = _calc_stats([p.ev_ebitda for p in peers if p.ev_ebitda > 0])
    p_e_stats = _calc_stats([p.p_e for p in peers if p.p_e > 0])
    ev_rev_stats = _calc_stats([p.ev_revenue for p in peers if p.ev_revenue > 0])

    implied_ev = target_ebitda * ev_ebitda_stats.median
    implied_equity = implied_ev - target_net_debt
    implied_price = implied_equity / shares_outstanding if shares_outstanding > 0 else 0.0

    return CompsResult(
        peers=peers,
        ev_ebitda_stats=ev_ebitda_stats,
        p_e_stats=p_e_stats,
        ev_revenue_stats=ev_rev_stats,
        implied_ev_median=implied_ev,
        implied_equity_median=implied_equity,
        implied_price_per_share=implied_price,
    )


def _empty_comps(note: str) -> CompsResult:
    empty = MultiplesSummary(0, 0, 0, 0, 0, 0)
    return CompsResult(
        peers=[], ev_ebitda_stats=empty, p_e_stats=empty, ev_revenue_stats=empty,
        implied_ev_median=None, implied_equity_median=None, implied_price_per_share=None,
        basis="unavailable", basis_note=note,
    )


def _single(value: Optional[float]) -> MultiplesSummary:
    return MultiplesSummary(value, value, value, value, value, value) if value else MultiplesSummary(0, 0, 0, 0, 0, 0)


def _industry_comps(
    target_ebitda: float,
    target_net_debt: float,
    shares_outstanding: float,
    region: Optional[str],
    sector: Optional[str],
) -> CompsResult:
    from financial_engine.benchmarks import industry_benchmark

    bench = industry_benchmark(region, sector)
    if not bench:
        return _empty_comps(f"No peer set supplied and no Damodaran industry matches sector {sector!r}.")
    if not bench.get("ev_ebitda"):
        return _empty_comps(
            f"Sector matches Damodaran {bench['industry']} ({bench['sample']}), which publishes no "
            "EV/EBITDA multiple for it, so no comps value."
        )
    if target_ebitda <= 0:
        return _empty_comps("EBITDA is not positive, so an EV/EBITDA multiple cannot value the company.")
    multiple = bench["ev_ebitda"]
    implied_ev = target_ebitda * multiple
    implied_equity = implied_ev - target_net_debt
    return CompsResult(
        peers=[],
        ev_ebitda_stats=_single(multiple),
        p_e_stats=_single(None),
        ev_revenue_stats=_single(bench.get("ev_sales")),
        implied_ev_median=implied_ev,
        implied_equity_median=implied_equity,
        implied_price_per_share=implied_equity / shares_outstanding if shares_outstanding > 0 else 0.0,
        basis="industry",
        basis_note=(
            f"Damodaran {bench['industry']} EV/EBITDA {multiple:.2f}x "
            f"({bench['sample']}, {bench['ev_ebitda_firms']} firms in its EV/EBITDA file, "
            f"file updated {bench['files']['vebitda']['updated']}): {bench['files']['vebitda']['url']}"
        ),
    )
