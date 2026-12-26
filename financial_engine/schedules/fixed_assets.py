"""
Fixed Assets Schedule: Opening Net Block, Capex, Depreciation, and Closing Net Block roll-forward.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple


@dataclass
class FixedAssetsSchedule:
    """Fixed assets schedule and roll-forward across projection periods."""
    opening_net_block: List[float] = field(default_factory=list)
    capex: List[float] = field(default_factory=list)
    depreciation: List[float] = field(default_factory=list)
    closing_net_block: List[float] = field(default_factory=list)


def yearly_wear(depreciation: Sequence[Optional[float]], fixed_assets: Sequence[Optional[float]],
                sales: Sequence[Optional[float]]) -> Tuple[Optional[float], float]:
    """Share of fixed assets that wears out in a year, and depreciation those assets cannot explain as a share of sales.

    All years count together against the average of opening and closing balances, because one large
    purchase makes a single year's rate meaningless. A year that lacks a figure is left out. A company
    that held no fixed assets has no rate.
    """
    years = [(worn, (opening + closing) / 2.0, sold)
             for worn, opening, closing, sold in zip(depreciation[1:], fixed_assets, fixed_assets[1:], sales[1:])
             if worn is not None and opening is not None and closing is not None and sold is not None]
    worn, held, sold = (sum(year[i] for year in years) for i in range(3))
    rate = min(1.0, worn / held) if held > 0 else None
    return rate, max(0.0, worn - held) / sold if sold > 0 else 0.0


def build_fixed_assets_schedule(
    hist_net_block: List[float],
    proj_revenue: List[float],
    proj_capex_pct: List[float],
    proj_depr_pct: List[float],
) -> FixedAssetsSchedule:
    """
    Rolls forward PP&E / Net Block:
    Closing(t) = Opening(t) + Capex(t) - Depreciation(t)
    where Opening(t) = Closing(t-1)
    """
    n_proj = len(proj_revenue)
    opening_nb: List[float] = []
    capex_list: List[float] = []
    depr_list: List[float] = []
    closing_nb: List[float] = []

    last_closing = hist_net_block[-1]

    for i in range(n_proj):
        open_val = last_closing
        capex_val = proj_revenue[i] * proj_capex_pct[i]
        depr_val = open_val * proj_depr_pct[i]
        close_val = open_val + capex_val - depr_val

        opening_nb.append(open_val)
        capex_list.append(capex_val)
        depr_list.append(depr_val)
        closing_nb.append(close_val)

        last_closing = close_val

    return FixedAssetsSchedule(
        opening_net_block=opening_nb,
        capex=capex_list,
        depreciation=depr_list,
        closing_net_block=closing_nb,
    )
