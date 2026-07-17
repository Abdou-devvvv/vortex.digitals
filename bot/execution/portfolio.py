"""In-memory portfolio + PnL tracker.

Mark-to-market equity uses the current midpoint of each held token. If we
don't have a live mid we fall back to average cost — conservative, since
it hides paper gains but also hides paper losses.
"""

from __future__ import annotations

from bot.logger import get_logger
from bot.models import Position, Side

log = get_logger(__name__)


class Portfolio:
    def __init__(self, starting_cash_usdc: float) -> None:
        self.cash: float = starting_cash_usdc
        self.positions: dict[str, Position] = {}
        self._marks: dict[str, float] = {}
        self._realized_total: float = 0.0

    # ---- Marks --------------------------------------------------------

    def set_mark(self, token_id: str, mark_price: float) -> None:
        self._marks[token_id] = mark_price

    def mark_price(self, token_id: str) -> float:
        if token_id in self._marks:
            return self._marks[token_id]
        pos = self.positions.get(token_id)
        return pos.avg_cost if pos else 0.0

    # ---- Fills --------------------------------------------------------

    def apply_fill(self, token_id: str, side: Side, size: float,
                   price: float) -> None:
        """Book a fill. Updates cash, position, and realized PnL."""
        if size <= 0:
            return
        pos = self.positions.get(token_id)
        if pos is None:
            from bot.models import Outcome
            pos = Position(token_id=token_id, outcome=Outcome.YES)
            self.positions[token_id] = pos

        signed_size = size if side is Side.BUY else -size
        notional = size * price

        if side is Side.BUY:
            self.cash -= notional
            # Weighted-average cost.
            new_shares = pos.shares + signed_size
            if new_shares > 0:
                total_cost = pos.avg_cost * pos.shares + notional
                pos.avg_cost = total_cost / new_shares
            pos.shares = new_shares
        else:
            self.cash += notional
            # Realize PnL on shares sold.
            realized = (price - pos.avg_cost) * size
            pos.realized_pnl += realized
            self._realized_total += realized
            pos.shares += signed_size    # signed_size is negative here
            if pos.shares <= 1e-9:
                pos.shares = 0.0
                pos.avg_cost = 0.0

    # ---- Snapshots ----------------------------------------------------

    def gross_exposure(self) -> float:
        total = 0.0
        for tid, pos in self.positions.items():
            if pos.shares <= 0:
                continue
            total += pos.shares * self.mark_price(tid)
        return total

    def equity(self) -> float:
        """Cash + marked-to-market position value."""
        return self.cash + self.gross_exposure()

    def realized_pnl(self) -> float:
        return self._realized_total

    def unrealized_pnl(self) -> float:
        total = 0.0
        for tid, pos in self.positions.items():
            if pos.shares <= 0:
                continue
            total += pos.shares * (self.mark_price(tid) - pos.avg_cost)
        return total

    def snapshot(self) -> dict[str, float]:
        return {
            "cash_usdc": self.cash,
            "equity_usdc": self.equity(),
            "gross_exposure_usdc": self.gross_exposure(),
            "realized_pnl_usdc": self.realized_pnl(),
            "unrealized_pnl_usdc": self.unrealized_pnl(),
            "n_positions": sum(1 for p in self.positions.values() if p.shares > 0),
        }
