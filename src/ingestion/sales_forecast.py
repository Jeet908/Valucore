"""Five years of sales growth for a listed company, worked out from its own accounts."""
from __future__ import annotations

from typing import List, Sequence, Tuple

from financial_engine.valuation.bank_model import straight_line

MAX_START = 0.35
SHARE_KEPT = (0.95, 0.88, 0.80, 0.72, 0.65)  # of the company's own average, in each forecast year


def forecast_sales_growth(revenue: Sequence[float], long_run_growth: float) -> Tuple[List[float], str]:
    """Growth for each forecast year, and the sentence that tells a reader how it was set.

    Growth moves from the company's own average towards the long-run growth and never passes it, so no
    company speeds up when its forecast ends. One still growing faster then drops to the long-run growth.
    """
    rates = [(later - earlier) / earlier for earlier, later in zip(revenue, revenue[1:]) if earlier > 0]
    if not rates:
        raise ValueError("At least two positive-revenue periods are required to calibrate growth.")
    own = sum(rates) / len(rates)
    if own < long_run_growth:
        path = straight_line(max(own, 0.0), long_run_growth)
    else:
        path = [max(min(own, MAX_START) * share, long_run_growth) for share in SHARE_KEPT]
    path = [round(growth, 4) for growth in path]
    return path, _explained(own, len(rates), path)


def _explained(own: float, years: int, path: Sequence[float]) -> str:
    span = "in the last year" if years == 1 else f"a year on average over the last {years} years"
    history = f"sales {'grew' if own >= 0 else 'fell'} {abs(own):.1%} {span}"
    first, last = path[0], path[-1]
    if first == last:
        return f"Sales growth {first:.2%} a year: {history}, close to the long-run growth above."
    if first > last:
        reason = f", and we start from no more than {MAX_START:.0%}" if own > MAX_START else ""
    elif own < 0:
        reason = ", and we assume they stop falling and catch up with the long-run growth above"
    else:
        reason = ", less than the long-run growth above, and we assume they catch up with it"
    return (f"Sales growth {first:.2%} in the first year, {'slowing' if first > last else 'rising'} to {last:.2%} in the fifth: "
            f"{history}{reason}. How fast growth changes is our assumption, not a published figure.")
