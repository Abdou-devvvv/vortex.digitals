"""Domain models. Kept small and independent of the API clients."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class Outcome(str, Enum):
    YES = "YES"
    NO = "NO"


@dataclass(frozen=True)
class BookLevel:
    price: float   # in dollars, 0..1
    size: float    # in shares (== USDC exposure since shares settle 0 or 1)


@dataclass
class OrderBook:
    token_id: str
    bids: list[BookLevel] = field(default_factory=list)   # sorted desc by price
    asks: list[BookLevel] = field(default_factory=list)   # sorted asc  by price
    timestamp: float = 0.0

    @property
    def best_bid(self) -> BookLevel | None:
        return self.bids[0] if self.bids else None

    @property
    def best_ask(self) -> BookLevel | None:
        return self.asks[0] if self.asks else None

    @property
    def mid(self) -> float | None:
        if not (self.bids and self.asks):
            return None
        return (self.bids[0].price + self.asks[0].price) / 2

    @property
    def spread_bps(self) -> float | None:
        if not (self.bids and self.asks):
            return None
        mid = self.mid or 1.0
        return (self.asks[0].price - self.bids[0].price) / mid * 10_000

    def vwap_ask(self, size: float) -> float | None:
        """Volume-weighted price to *buy* `size` shares by taking asks."""
        return _vwap(self.asks, size)

    def vwap_bid(self, size: float) -> float | None:
        """Volume-weighted price to *sell* `size` shares by hitting bids."""
        return _vwap(self.bids, size)


def _vwap(levels: list[BookLevel], size: float) -> float | None:
    if size <= 0 or not levels:
        return None
    filled = 0.0
    notional = 0.0
    for lvl in levels:
        take = min(lvl.size, size - filled)
        if take <= 0:
            break
        notional += take * lvl.price
        filled += take
        if filled >= size:
            return notional / filled
    return None  # not enough depth


@dataclass
class Market:
    """A Polymarket binary market (YES/NO)."""
    condition_id: str
    slug: str
    question: str
    category: str
    end_date_iso: str
    yes_token_id: str
    no_token_id: str
    liquidity_usdc: float = 0.0
    volume_24h_usdc: float = 0.0
    active: bool = True
    closed: bool = False


@dataclass
class Position:
    token_id: str
    outcome: Outcome
    shares: float = 0.0
    avg_cost: float = 0.0      # weighted average $ per share paid
    realized_pnl: float = 0.0

    def notional(self, mark_price: float) -> float:
        return self.shares * mark_price

    def unrealized_pnl(self, mark_price: float) -> float:
        return self.shares * (mark_price - self.avg_cost)


@dataclass
class Order:
    token_id: str
    side: Side
    price: float
    size: float
    strategy: str
    id: str | None = None
    filled: float = 0.0
    status: str = "NEW"    # NEW | LIVE | FILLED | CANCELLED | REJECTED
