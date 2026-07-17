"""Strategy base — every strategy emits a list of Signals per tick."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from bot.models import Market, OrderBook, Side


@dataclass
class Signal:
    """A proposed trade. The risk manager decides if we actually take it."""
    token_id: str
    side: Side
    price: float           # limit price (best available for takers)
    size: float            # in shares
    edge_bps: float        # our estimated edge over fair value, in bps
    strategy: str
    reason: str = ""       # human-readable, logged
    linked_signal: "Signal | None" = None   # e.g. arb pair


class Strategy(ABC):
    """Pure function of (market, books) → signals. Stateful strategies keep
    their own state, but they must not mutate the market or the books."""

    name: str = "base"

    @abstractmethod
    def evaluate(
        self,
        market: Market,
        books: dict[str, OrderBook],
    ) -> list[Signal]:
        ...

    def on_fill(self, signal: Signal, filled_size: float,
                fill_price: float) -> None:
        """Hook for strategies that need to track inventory (market maker)."""
        pass
