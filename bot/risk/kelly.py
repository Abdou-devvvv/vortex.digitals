"""Kelly sizing for binary bets.

Classic Kelly for a bet paying `b` net units per unit staked with win
probability `p`:

    f* = (p * b - (1 - p)) / b       (fraction of bankroll to bet)

We always use a *fractional* Kelly (e.g. 0.25 × f*) — full Kelly is
mathematically optimal for log-utility maximization but has enormous
variance in practice, and small errors in `p` blow it up.
"""

from __future__ import annotations


def fractional_kelly_size(
    *,
    edge_bps: float,
    price: float,
    bankroll_usdc: float,
    kelly_fraction: float = 0.25,
    max_position_usdc: float | None = None,
) -> float:
    """Return recommended stake in USDC.

    `edge_bps` is our estimated edge over the market's implied probability,
    in basis points. `price` is the buy price of a YES-like share (0..1).

    A share bought at `price` pays out $1 on win, so:
      net_odds b = (1 - price) / price
      market-implied p = price
      our estimated p = price + edge_bps/10_000
    """
    if not (0 < price < 1):
        return 0.0
    if edge_bps <= 0 or bankroll_usdc <= 0:
        return 0.0

    p = min(0.999, price + edge_bps / 10_000)
    b = (1 - price) / price
    f_star = (p * b - (1 - p)) / b
    if f_star <= 0:
        return 0.0

    stake = bankroll_usdc * f_star * kelly_fraction
    if max_position_usdc is not None:
        stake = min(stake, max_position_usdc)
    return max(0.0, stake)
