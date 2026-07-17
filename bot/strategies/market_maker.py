"""Inventory-aware market maker.

Basic idea: quote both sides of the book at fair_value ± spread/2, earn
the spread on every round trip. Two things stop us from getting steamrolled
by informed flow:

  1. **Fair-value tracking.** We use the current midpoint (or an EWMA of it)
     as fair. If the book moves against our resting orders we requote.
  2. **Inventory skew.** As we accumulate a position, we shift both quotes
     *away* from our inventory so the market rebalances us out. Full skew
     at max inventory means we quote asks aggressively (to unload) and bids
     defensively (to avoid stacking more).

Loss profile: bounded. The worst case per round trip is that we get run over
on one side and pay a taker exit price. Inventory cap + circuit breakers
handle the tail.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from bot.config import MarketMakerConfig
from bot.logger import get_logger
from bot.models import Market, OrderBook, Side
from bot.strategies.base import Signal, Strategy

log = get_logger(__name__)


@dataclass
class _State:
    inventory_shares: float = 0.0
    avg_cost: float = 0.0
    ewma_mid: float | None = None
    last_quote_mid: float | None = None
    quote_history: list[tuple[float, float]] = field(default_factory=list)


class MarketMakerStrategy(Strategy):
    name = "market_maker"

    def __init__(self, cfg: MarketMakerConfig) -> None:
        self.cfg = cfg
        self._state: dict[str, _State] = {}   # keyed by token_id

    # ---- Public API ----------------------------------------------------

    def evaluate(self, market: Market,
                 books: dict[str, OrderBook]) -> list[Signal]:
        if not self.cfg.enabled:
            return []

        # Only market-make one side of each binary market — YES is enough,
        # since NO is 1 - YES and quoting both would double our exposure
        # without adding edge.
        book = books.get(market.yes_token_id)
        if not book or not book.best_bid or not book.best_ask:
            return []

        fair = self._fair_value(market.yes_token_id, book)
        if fair is None or not (0.01 < fair < 0.99):
            return []   # avoid extremes — thin books, cliff-edge PnL

        state = self._state.setdefault(market.yes_token_id, _State())
        if not self._should_requote(state, fair):
            return []
        state.last_quote_mid = fair

        # Half-spread, floored at min_spread_bps/2.
        half_spread = max(
            self.cfg.target_spread_bps / 2 / 10_000,
            self.cfg.min_spread_bps / 2 / 10_000,
        )

        # Inventory skew: shift mid by up to inventory_skew_bps when at cap.
        # Positive inventory (long YES) → shift quotes DOWN (want to sell).
        max_shares = self.cfg.max_inventory_usdc / max(fair, 0.01)
        inv_ratio = 0.0
        if max_shares > 0:
            inv_ratio = max(-1.0, min(1.0, state.inventory_shares / max_shares))
        skew = -inv_ratio * self.cfg.inventory_skew_bps / 10_000

        bid_price = _round_price(fair + skew - half_spread)
        ask_price = _round_price(fair + skew + half_spread)

        # Size shrinks as inventory approaches cap, per-side.
        headroom_long = max(0.0, max_shares - state.inventory_shares)
        headroom_short = max(0.0, max_shares + state.inventory_shares)
        # Per-quote size = a chunk of the headroom on that side (don't dump
        # the entire cap into one order — leaves room for adverse selection).
        chunk = max_shares * 0.25 if max_shares > 0 else 0.0
        bid_size = min(chunk, headroom_long)
        ask_size = min(chunk, headroom_short)

        signals: list[Signal] = []
        if bid_size > 0 and bid_price > 0:
            signals.append(Signal(
                token_id=market.yes_token_id,
                side=Side.BUY,
                price=bid_price,
                size=bid_size,
                edge_bps=(fair - bid_price) / fair * 10_000,
                strategy=self.name,
                reason=(f"MM bid @ ${bid_price:.4f} (fair {fair:.4f}, "
                        f"inv {state.inventory_shares:+.2f})"),
            ))
        if ask_size > 0 and ask_price < 1:
            signals.append(Signal(
                token_id=market.yes_token_id,
                side=Side.SELL,
                price=ask_price,
                size=ask_size,
                edge_bps=(ask_price - fair) / fair * 10_000,
                strategy=self.name,
                reason=(f"MM ask @ ${ask_price:.4f} (fair {fair:.4f}, "
                        f"inv {state.inventory_shares:+.2f})"),
            ))
        return signals

    def on_fill(self, signal: Signal, filled_size: float,
                fill_price: float) -> None:
        st = self._state.setdefault(signal.token_id, _State())
        delta = filled_size if signal.side is Side.BUY else -filled_size
        new_inv = st.inventory_shares + delta
        # Update weighted avg cost for the long book.
        if signal.side is Side.BUY:
            total_cost = st.avg_cost * st.inventory_shares + fill_price * filled_size
            st.avg_cost = total_cost / new_inv if new_inv != 0 else 0
        st.inventory_shares = new_inv

    # ---- Internals -----------------------------------------------------

    def _fair_value(self, token_id: str, book: OrderBook) -> float | None:
        mid = book.mid
        if mid is None:
            return None

        st = self._state.setdefault(token_id, _State())
        if self.cfg.fair_value_source == "midpoint":
            return mid
        if self.cfg.fair_value_source == "vwap":
            # VWAP over top-of-book size on each side.
            b, a = book.best_bid, book.best_ask
            if not (b and a):
                return mid
            total = b.size + a.size
            if total <= 0:
                return mid
            return (b.price * a.size + a.price * b.size) / total
        # EWMA
        alpha = 0.2
        if st.ewma_mid is None:
            st.ewma_mid = mid
        else:
            st.ewma_mid = alpha * mid + (1 - alpha) * st.ewma_mid
        return st.ewma_mid

    def _should_requote(self, state: _State, fair: float) -> bool:
        if state.last_quote_mid is None:
            return True
        move = abs(fair - state.last_quote_mid) / max(state.last_quote_mid, 1e-9)
        return move * 10_000 >= self.cfg.requote_threshold_bps


def _round_price(p: float) -> float:
    """Polymarket ticks at 1 cent on most binaries. Round to 3 dp to be safe."""
    return max(0.001, min(0.999, round(p, 3)))
