"""Main live/dry-run loop."""

from __future__ import annotations

import time
from typing import Callable

from bot.clients.clob import ClobClient
from bot.clients.gamma import GammaClient
from bot.config import Config
from bot.execution.engine import ExecutionEngine
from bot.execution.portfolio import Portfolio
from bot.logger import get_logger
from bot.models import Market, OrderBook
from bot.risk.manager import RiskManager
from bot.strategies import (
    ArbitrageStrategy,
    MarketMakerStrategy,
    MeanReversionStrategy,
    Strategy,
)

log = get_logger(__name__)


class Runner:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.gamma = GammaClient(cfg.gamma_url)
        self.clob = ClobClient(
            base_url=cfg.clob_url,
            api_key=cfg.api_key,
            api_secret=cfg.api_secret,
            api_passphrase=cfg.api_passphrase,
            private_key=cfg.private_key,
            proxy_address=cfg.proxy_address,
            dry_run=(cfg.mode != "live"),
        )
        self.portfolio = Portfolio(cfg.risk.bankroll_usdc)
        self.risk = RiskManager(cfg.risk, self.portfolio)
        self.executor = ExecutionEngine(self.clob, self.portfolio)
        self.strategies: list[Strategy] = _build_strategies(cfg)

    def run_forever(self, stop_after_ticks: int | None = None,
                    on_tick: Callable[[dict], None] | None = None) -> None:
        log.info("bot online — mode=%s, %d strategies, bankroll=$%.2f",
                 self.cfg.mode, len(self.strategies), self.cfg.risk.bankroll_usdc)
        tick = 0
        while True:
            tick += 1
            try:
                self._one_tick()
            except KeyboardInterrupt:
                log.info("bye")
                return
            except Exception as e:
                log.exception("tick failed: %s", e)

            snapshot = {
                **self.portfolio.snapshot(),
                **self.risk.snapshot(),
                "tick": tick,
            }
            if on_tick:
                on_tick(snapshot)
            log.info(
                "tick %d | equity=$%.2f | gross=$%.2f | pnl=$%.2f (realized $%.2f) | halted=%s",
                tick, snapshot["equity_usdc"], snapshot["gross_exposure_usdc"],
                self.portfolio.equity() - self.cfg.risk.bankroll_usdc,
                self.portfolio.realized_pnl(),
                snapshot.get("halted") or "no",
            )
            if stop_after_ticks and tick >= stop_after_ticks:
                return
            time.sleep(self.cfg.poll_interval_sec)

    def _one_tick(self) -> None:
        markets = self._pick_markets()
        if not markets:
            return

        token_ids = [tid for m in markets for tid in (m.yes_token_id,
                                                     m.no_token_id)]
        books = self.clob.get_books(token_ids)

        # Update marks.
        for tid, book in books.items():
            if book.mid is not None:
                self.portfolio.set_mark(tid, book.mid)

        self.risk.tick()

        approved: list = []
        for market in markets:
            for strat in self.strategies:
                sub = {tid: books[tid] for tid in (market.yes_token_id,
                                                   market.no_token_id)
                       if tid in books}
                for sig in strat.evaluate(market, sub):
                    d = self.risk.approve(sig)
                    if d.approved:
                        approved.append((sig, d.sized_shares, strat))
                    else:
                        log.debug("rejected %s signal (%s): %s",
                                  sig.strategy, sig.reason, d.reason)

        if approved:
            self.executor.execute(approved, books)

    def _pick_markets(self) -> list[Market]:
        try:
            raw = self.gamma.list_active_markets(limit=200)
        except Exception as e:
            log.warning("gamma fetch failed: %s", e)
            return []
        f = self.cfg.market_filter
        out: list[Market] = []
        now = time.time()
        for m in raw:
            if m.closed or not m.active:
                continue
            if f.include_only and m.condition_id not in f.include_only:
                continue
            if m.category and m.category in f.exclude_categories:
                continue
            if m.liquidity_usdc < f.min_liquidity_usdc:
                continue
            if m.volume_24h_usdc < f.min_volume_24h_usdc:
                continue
            hrs = _hours_to(m.end_date_iso, now)
            if hrs is None:
                continue
            if hrs < f.min_hours_to_close or hrs > f.max_hours_to_close:
                continue
            out.append(m)
        return out


def _build_strategies(cfg: Config) -> list[Strategy]:
    out: list[Strategy] = []
    if cfg.strategies.arbitrage.enabled:
        out.append(ArbitrageStrategy(
            cfg.strategies.arbitrage,
            fee_bps=cfg.risk.fee_bps,
            slippage_bps=cfg.risk.slippage_bps,
        ))
    if cfg.strategies.market_maker.enabled:
        out.append(MarketMakerStrategy(cfg.strategies.market_maker))
    if cfg.strategies.mean_reversion.enabled:
        out.append(MeanReversionStrategy(cfg.strategies.mean_reversion))
    return out


def _hours_to(iso: str, now: float) -> float | None:
    if not iso:
        return None
    try:
        from datetime import datetime
        # Gamma uses "2024-11-05T23:59:59Z" style.
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (dt.timestamp() - now) / 3600
    except (ValueError, TypeError):
        return None
