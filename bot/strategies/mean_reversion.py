"""Mean-reversion on midprice z-score.

Prediction market prices often overshoot on breaking news then drift back
within hours as more traders weigh in. If we see the midprice N standard
deviations away from a rolling mean, we fade it — buy YES when it dips,
sell when it spikes.

Entry:  |z| >= z_entry
Exit:   |z| <= z_exit  OR  stop_loss_bps hit  OR  window elapsed
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from bot.config import MeanReversionConfig
from bot.logger import get_logger
from bot.models import Market, OrderBook, Side
from bot.strategies.base import Signal, Strategy

log = get_logger(__name__)


@dataclass
class _State:
    prices: deque[tuple[float, float]] = field(default_factory=deque)  # (ts, mid)
    position_shares: float = 0.0
    entry_price: float = 0.0


class MeanReversionStrategy(Strategy):
    name = "mean_reversion"

    def __init__(self, cfg: MeanReversionConfig) -> None:
        self.cfg = cfg
        self._state: dict[str, _State] = {}
        self._lookback_sec = cfg.lookback_min * 60.0

    def evaluate(self, market: Market,
                 books: dict[str, OrderBook]) -> list[Signal]:
        if not self.cfg.enabled:
            return []

        book = books.get(market.yes_token_id)
        if not book or book.mid is None:
            return []

        st = self._state.setdefault(market.yes_token_id, _State())
        now = book.timestamp
        st.prices.append((now, book.mid))
        # Drop old.
        cutoff = now - self._lookback_sec
        while st.prices and st.prices[0][0] < cutoff:
            st.prices.popleft()

        if len(st.prices) < 30:
            return []   # not enough history for a stable mean

        mids = [p for _, p in st.prices]
        mean = sum(mids) / len(mids)
        var = sum((p - mean) ** 2 for p in mids) / len(mids)
        std = math.sqrt(var)
        if std < 1e-6:
            return []
        z = (book.mid - mean) / std

        # Currently in a position → check exits.
        if st.position_shares != 0:
            side = Side.SELL if st.position_shares > 0 else Side.BUY
            adverse_bps = (
                (st.entry_price - book.mid) / st.entry_price * 10_000
                if st.position_shares > 0
                else (book.mid - st.entry_price) / st.entry_price * 10_000
            )
            take_profit = abs(z) <= self.cfg.z_exit
            stop_out = adverse_bps >= self.cfg.stop_loss_bps
            if take_profit or stop_out:
                size = abs(st.position_shares)
                st.position_shares = 0
                return [Signal(
                    token_id=market.yes_token_id,
                    side=side,
                    price=book.best_bid.price if side is Side.SELL
                          else book.best_ask.price,
                    size=size,
                    edge_bps=abs(z) * 100,
                    strategy=self.name,
                    reason=("stop_loss" if stop_out
                            else f"reverted to |z|={abs(z):.2f}"),
                )]
            return []

        # No position → check for entry.
        if abs(z) < self.cfg.z_entry:
            return []

        best = book.best_ask if z < 0 else book.best_bid
        if not best:
            return []

        # z < 0 → price is below mean → BUY YES (fade the dip).
        side = Side.BUY if z < 0 else Side.SELL
        max_shares = self.cfg.max_size_usdc / max(best.price, 0.01)
        size = min(max_shares, best.size)
        if size <= 0:
            return []

        st.position_shares = size if side is Side.BUY else -size
        st.entry_price = best.price

        return [Signal(
            token_id=market.yes_token_id,
            side=side,
            price=best.price,
            size=size,
            edge_bps=abs(z) * 100,   # rough — z-score * 100 as bps-ish edge
            strategy=self.name,
            reason=f"z={z:+.2f} vs mean {mean:.4f} (std {std:.4f})",
        )]
