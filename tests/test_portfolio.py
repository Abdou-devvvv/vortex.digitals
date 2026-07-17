from bot.execution.portfolio import Portfolio
from bot.models import Side


def test_buy_and_sell_realizes_pnl():
    p = Portfolio(1000)
    p.apply_fill("X", Side.BUY, 100, 0.40)
    assert p.cash == 960
    p.set_mark("X", 0.50)
    assert p.equity() == 960 + 100 * 0.50
    assert p.unrealized_pnl() == 100 * (0.50 - 0.40)

    p.apply_fill("X", Side.SELL, 100, 0.60)
    assert p.cash == 960 + 60
    assert p.realized_pnl() == 100 * (0.60 - 0.40)


def test_weighted_avg_cost():
    p = Portfolio(1000)
    p.apply_fill("X", Side.BUY, 100, 0.40)
    p.apply_fill("X", Side.BUY, 100, 0.60)
    assert abs(p.positions["X"].avg_cost - 0.50) < 1e-9


def test_gross_exposure_uses_marks():
    p = Portfolio(1000)
    p.apply_fill("A", Side.BUY, 100, 0.4)
    p.apply_fill("B", Side.BUY, 100, 0.6)
    p.set_mark("A", 0.5)
    p.set_mark("B", 0.7)
    assert p.gross_exposure() == 100 * 0.5 + 100 * 0.7
