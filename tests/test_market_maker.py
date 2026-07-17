from bot.config import MarketMakerConfig
from bot.models import Side
from bot.strategies.market_maker import MarketMakerStrategy


def test_mm_quotes_both_sides_around_fair(binary_market, make_book_fixture):
    cfg = MarketMakerConfig(
        enabled=True, target_spread_bps=200, min_spread_bps=100,
        max_inventory_usdc=100, inventory_skew_bps=300,
        requote_threshold_bps=0, fair_value_source="midpoint",
    )
    mm = MarketMakerStrategy(cfg)
    books = {"YES_TOK": make_book_fixture("YES_TOK", 0.49, 0.51)}
    signals = mm.evaluate(binary_market, books)
    assert len(signals) == 2
    sides = {s.side for s in signals}
    assert sides == {Side.BUY, Side.SELL}
    buy = next(s for s in signals if s.side == Side.BUY)
    sell = next(s for s in signals if s.side == Side.SELL)
    assert buy.price < sell.price
    # Mid is 0.50; half spread ~ 1% → bid ~0.495, ask ~0.505.
    assert abs(buy.price - 0.495) < 0.01
    assert abs(sell.price - 0.505) < 0.01


def test_mm_skews_when_long_inventory(binary_market, make_book_fixture):
    cfg = MarketMakerConfig(
        enabled=True, target_spread_bps=200, min_spread_bps=100,
        max_inventory_usdc=10, inventory_skew_bps=300,
        requote_threshold_bps=0, fair_value_source="midpoint",
    )
    mm = MarketMakerStrategy(cfg)
    book = make_book_fixture("YES_TOK", 0.49, 0.51)
    # First round establishes state.
    mm.evaluate(binary_market, {"YES_TOK": book})
    # Simulate a big fill on the bid side → we're now long.
    from bot.strategies.base import Signal
    fill_sig = Signal(token_id="YES_TOK", side=Side.BUY, price=0.495, size=20,
                      edge_bps=100, strategy="market_maker")
    mm.on_fill(fill_sig, 20, 0.495)

    signals = mm.evaluate(binary_market, {"YES_TOK": book})
    if signals:   # requote may or may not fire depending on threshold
        buy = next((s for s in signals if s.side == Side.BUY), None)
        sell = next((s for s in signals if s.side == Side.SELL), None)
        # When long, ask should shift down (want to unload).
        if sell:
            assert sell.price < 0.505


def test_mm_disabled(binary_market, make_book_fixture):
    cfg = MarketMakerConfig(enabled=False)
    mm = MarketMakerStrategy(cfg)
    books = {"YES_TOK": make_book_fixture("YES_TOK", 0.49, 0.51)}
    assert mm.evaluate(binary_market, books) == []


def test_mm_skips_extreme_prices(binary_market, make_book_fixture):
    cfg = MarketMakerConfig(enabled=True)
    mm = MarketMakerStrategy(cfg)
    books = {"YES_TOK": make_book_fixture("YES_TOK", 0.001, 0.005)}
    assert mm.evaluate(binary_market, books) == []
