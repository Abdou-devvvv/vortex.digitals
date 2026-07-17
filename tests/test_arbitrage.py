from bot.config import ArbitrageConfig
from bot.strategies.arbitrage import ArbitrageStrategy


def test_arb_fires_when_yes_plus_no_less_than_one(binary_market, make_book_fixture):
    cfg = ArbitrageConfig(enabled=True, min_profit_bps=40, max_size_usdc=50)
    strat = ArbitrageStrategy(cfg, fee_bps=0, slippage_bps=0)

    books = {
        "YES_TOK": make_book_fixture("YES_TOK", 0.51, 0.53),
        "NO_TOK":  make_book_fixture("NO_TOK",  0.44, 0.46),
    }
    # cost per pair = 0.53 + 0.46 = 0.99 → 1 bp of edge (100 bps of cost)
    signals = strat.evaluate(binary_market, books)
    assert len(signals) == 2
    a, b = signals
    assert a.token_id != b.token_id
    assert a.linked_signal is b and b.linked_signal is a
    assert a.size == b.size > 0
    assert a.edge_bps >= 40


def test_arb_does_not_fire_when_yes_plus_no_at_or_above_one(binary_market, make_book_fixture):
    cfg = ArbitrageConfig(enabled=True, min_profit_bps=1, max_size_usdc=50)
    strat = ArbitrageStrategy(cfg, fee_bps=0, slippage_bps=0)
    books = {
        "YES_TOK": make_book_fixture("YES_TOK", 0.50, 0.55),
        "NO_TOK":  make_book_fixture("NO_TOK",  0.44, 0.50),
    }
    # 0.55 + 0.50 = 1.05 → no arb
    assert strat.evaluate(binary_market, books) == []


def test_arb_respects_min_profit_bps(binary_market, make_book_fixture):
    cfg = ArbitrageConfig(enabled=True, min_profit_bps=500, max_size_usdc=50)
    strat = ArbitrageStrategy(cfg, fee_bps=0, slippage_bps=0)
    books = {
        "YES_TOK": make_book_fixture("YES_TOK", 0.51, 0.53),
        "NO_TOK":  make_book_fixture("NO_TOK",  0.44, 0.46),
    }
    # 1% profit is only ~100 bps of cost — well under 500.
    assert strat.evaluate(binary_market, books) == []


def test_arb_fees_and_slippage_reduce_edge(binary_market, make_book_fixture):
    tight_cfg = ArbitrageConfig(enabled=True, min_profit_bps=90, max_size_usdc=50)
    books = {
        "YES_TOK": make_book_fixture("YES_TOK", 0.51, 0.53),
        "NO_TOK":  make_book_fixture("NO_TOK",  0.44, 0.46),
    }
    # No friction → passes.
    assert ArbitrageStrategy(tight_cfg, 0, 0).evaluate(binary_market, books)
    # 60 bps of friction eats it → fails.
    assert ArbitrageStrategy(tight_cfg, 30, 30).evaluate(binary_market, books) == []


def test_arb_size_capped_by_book_depth(binary_market, make_book_fixture):
    cfg = ArbitrageConfig(enabled=True, min_profit_bps=1, max_size_usdc=10_000)
    strat = ArbitrageStrategy(cfg, 0, 0)
    books = {
        "YES_TOK": make_book_fixture("YES_TOK", 0.51, 0.53, size=5),
        "NO_TOK":  make_book_fixture("NO_TOK",  0.44, 0.46, size=100),
    }
    signals = strat.evaluate(binary_market, books)
    assert signals[0].size == 5   # limited by the YES ask depth
