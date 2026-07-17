"""Risk manager — the last gate before an order is sent.

Rules enforced (in order):

  1. Circuit breaker: daily loss limit hit → reject everything until reset.
  2. Circuit breaker: peak-to-trough drawdown > cap → reject everything.
  3. Per-signal: min_edge_bps floor.
  4. Per-position: cap USDC exposure per market.
  5. Per-portfolio: total gross exposure cap.
  6. Sizing: recompute Signal.size to fit within all of the above.

If a signal survives it comes out with a `sized_shares` that may be smaller
than what the strategy asked for. If it's clipped to zero we reject it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date

from bot.config import RiskConfig
from bot.execution.portfolio import Portfolio
from bot.logger import get_logger
from bot.risk.kelly import fractional_kelly_size
from bot.strategies.base import Signal

log = get_logger(__name__)


@dataclass
class RiskDecision:
    approved: bool
    sized_shares: float = 0.0
    reason: str = ""


class RiskManager:
    def __init__(self, cfg: RiskConfig, portfolio: Portfolio) -> None:
        self.cfg = cfg
        self.portfolio = portfolio
        self._daily_start_equity = portfolio.equity()
        self._daily_date = date.today()
        self._peak_equity = portfolio.equity()
        self._halted_reason: str | None = None

    # ---- Daily / drawdown accounting ---------------------------------

    def tick(self) -> None:
        """Call this every loop iteration to update peak / daily reset."""
        today = date.today()
        if today != self._daily_date:
            self._daily_date = today
            self._daily_start_equity = self.portfolio.equity()
        eq = self.portfolio.equity()
        if eq > self._peak_equity:
            self._peak_equity = eq

    @property
    def halted(self) -> bool:
        return self._halted_reason is not None

    @property
    def halted_reason(self) -> str | None:
        return self._halted_reason

    def unhalt(self) -> None:
        """Manual reset — user typing e.g. `--unhalt` on the CLI."""
        self._halted_reason = None

    def _check_circuit_breakers(self) -> str | None:
        eq = self.portfolio.equity()

        # Daily loss.
        if self._daily_start_equity > 0:
            daily_pnl_pct = (eq - self._daily_start_equity) / self._daily_start_equity * 100
            if -daily_pnl_pct >= self.cfg.max_daily_loss_pct:
                return (f"daily loss {daily_pnl_pct:.2f}% >= "
                        f"cap {self.cfg.max_daily_loss_pct:.2f}%")

        # Drawdown.
        if self._peak_equity > 0:
            dd_pct = (self._peak_equity - eq) / self._peak_equity * 100
            if dd_pct >= self.cfg.max_drawdown_pct:
                return (f"drawdown {dd_pct:.2f}% >= "
                        f"cap {self.cfg.max_drawdown_pct:.2f}%")
        return None

    # ---- Signal approval ---------------------------------------------

    def approve(self, signal: Signal) -> RiskDecision:
        if self._halted_reason is None:
            self._halted_reason = self._check_circuit_breakers()
        if self._halted_reason:
            log.warning("HALTED: %s — rejecting %s signal on %s",
                        self._halted_reason, signal.strategy, signal.token_id[:12])
            return RiskDecision(False, 0.0, f"halted: {self._halted_reason}")

        # Edge floor.
        if signal.edge_bps < self.cfg.min_edge_bps:
            return RiskDecision(False, 0.0,
                                f"edge {signal.edge_bps:.0f} bps < "
                                f"floor {self.cfg.min_edge_bps:.0f} bps")

        # Kelly-sized dollar budget for this signal.
        if signal.strategy == "arbitrage":
            # For arb we don't Kelly — profit is deterministic. Just size to
            # what the signal asked, capped by policy.
            usdc_budget = min(
                signal.size * signal.price,
                self.cfg.max_position_usdc,
            )
        else:
            usdc_budget = fractional_kelly_size(
                edge_bps=signal.edge_bps,
                price=signal.price,
                bankroll_usdc=self.cfg.bankroll_usdc,
                kelly_fraction=self.cfg.kelly_fraction,
                max_position_usdc=self.cfg.max_position_usdc,
            )

        if usdc_budget <= 0:
            return RiskDecision(False, 0.0, "kelly / cap gave zero budget")

        # Gross-exposure cap.
        max_gross = self.cfg.bankroll_usdc * self.cfg.max_gross_exposure_pct / 100
        remaining_room = max_gross - self.portfolio.gross_exposure()
        if remaining_room <= 0:
            return RiskDecision(False, 0.0, "gross exposure cap reached")
        usdc_budget = min(usdc_budget, remaining_room)

        # Convert budget back into shares, and never exceed what the signal
        # itself asked for (which is bounded by book depth).
        shares_from_budget = usdc_budget / max(signal.price, 0.001)
        sized = min(signal.size, shares_from_budget)
        if sized <= 0:
            return RiskDecision(False, 0.0, "sizing collapsed to zero")

        return RiskDecision(True, sized, "ok")

    # ---- Bookkeeping snapshot ----------------------------------------

    def snapshot(self) -> dict[str, float | str]:
        return {
            "equity_usdc": self.portfolio.equity(),
            "gross_exposure_usdc": self.portfolio.gross_exposure(),
            "peak_equity_usdc": self._peak_equity,
            "daily_start_equity_usdc": self._daily_start_equity,
            "halted": self._halted_reason or "",
            "ts": time.time(),
        }
