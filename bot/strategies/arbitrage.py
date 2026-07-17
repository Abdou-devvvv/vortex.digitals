"""Same-market YES + NO arbitrage.

The invariant: for a binary market, YES + NO must settle to exactly $1
(one side pays out $1, the other pays out $0). So if we can *buy* both
sides today for a total cost of C < $1, we lock in $1 - C profit per share
pair no matter which side wins.

Real risk isn't market direction — it's execution risk: partial fills,
latency, book fading between the two legs. To manage that we:

  1. Only take posted liquidity (never rest orders).
  2. Size the trade to the min of the two ask depths available.
  3. Bake fees + a slippage buffer into the profitability check.
  4. Emit both legs as a linked pair so the executor can atomically decide
     to abort both if one fails.
"""

from __future__ import annotations

from bot.config import ArbitrageConfig
from bot.logger import get_logger
from bot.models import Market, OrderBook, Side
from bot.strategies.base import Signal, Strategy

log = get_logger(__name__)


class ArbitrageStrategy(Strategy):
    name = "arbitrage"

    def __init__(self, cfg: ArbitrageConfig, fee_bps: float = 0,
                 slippage_bps: float = 0) -> None:
        self.cfg = cfg
        self.fee_bps = fee_bps
        self.slippage_bps = slippage_bps

    def evaluate(self, market: Market,
                 books: dict[str, OrderBook]) -> list[Signal]:
        if not self.cfg.enabled:
            return []

        yes = books.get(market.yes_token_id)
        no = books.get(market.no_token_id)
        if not yes or not no:
            return []

        yes_ask = yes.best_ask
        no_ask = no.best_ask
        if not yes_ask or not no_ask:
            return []

        # Max risk-free pair size = min of the two ask sizes.
        max_shares_by_depth = min(yes_ask.size, no_ask.size)

        # Also cap by dollar limit from config.
        # Cost per pair ≈ yes_ask.price + no_ask.price.
        cost_per_pair = yes_ask.price + no_ask.price
        if cost_per_pair >= 1.0:
            return []   # no arb

        max_shares_by_dollars = self.cfg.max_size_usdc / cost_per_pair
        size = min(max_shares_by_depth, max_shares_by_dollars)
        if size <= 0:
            return []

        # Profit math with fee + slippage buffer.
        gross_profit_per_pair = 1.0 - cost_per_pair
        friction = cost_per_pair * (self.fee_bps + self.slippage_bps) / 10_000
        net_profit_per_pair = gross_profit_per_pair - friction

        # Profit as bps of cost.
        edge_bps = (net_profit_per_pair / cost_per_pair) * 10_000
        if edge_bps < self.cfg.min_profit_bps:
            return []

        yes_sig = Signal(
            token_id=market.yes_token_id,
            side=Side.BUY,
            price=yes_ask.price,
            size=size,
            edge_bps=edge_bps,
            strategy=self.name,
            reason=(f"YES+NO=${cost_per_pair:.4f} on '{market.slug}' → "
                    f"{edge_bps:.0f} bps risk-free"),
        )
        no_sig = Signal(
            token_id=market.no_token_id,
            side=Side.BUY,
            price=no_ask.price,
            size=size,
            edge_bps=edge_bps,
            strategy=self.name,
            reason="paired NO leg",
        )
        yes_sig.linked_signal = no_sig
        no_sig.linked_signal = yes_sig
        return [yes_sig, no_sig]
