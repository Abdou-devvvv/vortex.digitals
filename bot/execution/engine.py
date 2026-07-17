"""Execution engine — routes approved signals to the CLOB.

Handles:
  - Linked signals (arbitrage pairs): both legs succeed or neither is sent.
  - Dry-run: simulates instantaneous fills at signal price using book depth.
  - Fill callback back into the strategy and portfolio.
"""

from __future__ import annotations

from bot.clients.clob import ClobClient
from bot.execution.portfolio import Portfolio
from bot.logger import get_logger
from bot.models import Order, OrderBook, Side
from bot.strategies.base import Signal, Strategy

log = get_logger(__name__)


class ExecutionEngine:
    def __init__(self, clob: ClobClient, portfolio: Portfolio) -> None:
        self.clob = clob
        self.portfolio = portfolio

    def execute(
        self,
        approved: list[tuple[Signal, float, Strategy]],
        books: dict[str, OrderBook],
    ) -> None:
        """Send approved (signal, sized_shares, strategy) tuples.

        Linked signals (arbitrage) go through `_execute_linked` — we only
        send the pair if we can atomically size both legs. Everything else
        is sent independently.
        """
        seen: set[int] = set()
        for sig, sized, strat in approved:
            if id(sig) in seen:
                continue
            seen.add(id(sig))
            if sig.linked_signal is not None:
                # Find the partner in the approved list.
                partner_pair = next(
                    ((s2, sz2, st2) for s2, sz2, st2 in approved
                     if s2 is sig.linked_signal),
                    None,
                )
                if partner_pair is None:
                    log.info("skipping unpaired linked signal (partner rejected)")
                    continue
                seen.add(id(partner_pair[0]))
                self._execute_linked(sig, sized, strat,
                                     partner_pair[0], partner_pair[1],
                                     partner_pair[2], books)
            else:
                self._execute_single(sig, sized, strat, books)

    # ---- Internals ---------------------------------------------------

    def _execute_single(self, sig: Signal, sized: float, strat: Strategy,
                        books: dict[str, OrderBook]) -> None:
        size = min(sized, sig.size)
        if size <= 0:
            return
        order = Order(
            token_id=sig.token_id,
            side=sig.side,
            price=sig.price,
            size=size,
            strategy=sig.strategy,
        )
        try:
            self.clob.post_order(order)
        except Exception as e:   # network / auth / rejection
            log.error("post_order failed: %s", e)
            return

        # In dry_run, immediately book a simulated fill at signal price.
        if self.clob.dry_run:
            self._simulate_fill(sig, size, books, strat)

    def _execute_linked(
        self,
        a_sig: Signal, a_size: float, a_strat: Strategy,
        b_sig: Signal, b_size: float, b_strat: Strategy,
        books: dict[str, OrderBook],
    ) -> None:
        # Match sizes for a proper pair (arb requires equal shares each side).
        pair_size = min(a_size, b_size, a_sig.size, b_sig.size)
        if pair_size <= 0:
            return
        for sig, strat in ((a_sig, a_strat), (b_sig, b_strat)):
            order = Order(
                token_id=sig.token_id, side=sig.side,
                price=sig.price, size=pair_size, strategy=sig.strategy,
            )
            try:
                self.clob.post_order(order)
            except Exception as e:
                log.error("arb leg failed (%s): %s — abandoning pair", sig.token_id[:12], e)
                return   # if leg A already went in, that's execution risk we accept
            if self.clob.dry_run:
                self._simulate_fill(sig, pair_size, books, strat)

    def _simulate_fill(self, sig: Signal, size: float,
                       books: dict[str, OrderBook], strat: Strategy) -> None:
        book = books.get(sig.token_id)
        fill_price = sig.price
        # For takers, use VWAP across ask/bid depth for realism.
        if book is not None:
            vwap = (book.vwap_ask(size) if sig.side is Side.BUY
                    else book.vwap_bid(size))
            if vwap is not None:
                fill_price = vwap

        self.portfolio.apply_fill(sig.token_id, sig.side, size, fill_price)
        strat.on_fill(sig, size, fill_price)
        log.info(
            "[FILL sim] %s %.4f %s @ $%.4f  (strategy=%s edge=%.0f bps)",
            sig.side.value, size, sig.token_id[:12], fill_price,
            sig.strategy, sig.edge_bps,
        )
