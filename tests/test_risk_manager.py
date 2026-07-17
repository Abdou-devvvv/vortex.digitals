from bot.config import RiskConfig
from bot.execution.portfolio import Portfolio
from bot.models import Side
from bot.risk.manager import RiskManager
from bot.strategies.base import Signal


def _cfg(**overrides):
    base = dict(
        bankroll_usdc=1000,
        max_position_usdc=100,
        max_gross_exposure_pct=50,
        max_daily_loss_pct=3,
        max_drawdown_pct=15,
        kelly_fraction=0.25,
        min_edge_bps=50,
        fee_bps=0,
        slippage_bps=0,
    )
    base.update(overrides)
    return RiskConfig(**base)


def _sig(edge=200, size=100, price=0.5, strategy="market_maker"):
    return Signal(
        token_id="X", side=Side.BUY, price=price, size=size,
        edge_bps=edge, strategy=strategy,
    )


def test_rejects_below_min_edge():
    p = Portfolio(1000)
    rm = RiskManager(_cfg(min_edge_bps=100), p)
    d = rm.approve(_sig(edge=50))
    assert not d.approved


def test_approves_and_sizes_positive_edge():
    p = Portfolio(1000)
    rm = RiskManager(_cfg(), p)
    d = rm.approve(_sig(edge=300))
    assert d.approved
    assert d.sized_shares > 0


def test_arbitrage_bypasses_kelly():
    p = Portfolio(1000)
    rm = RiskManager(_cfg(), p)
    d = rm.approve(_sig(edge=60, strategy="arbitrage", size=200))
    assert d.approved
    # Arb sized by max_position_usdc / price = 100 / 0.5 = 200 shares.
    assert d.sized_shares == 200


def test_gross_exposure_cap():
    p = Portfolio(1000)
    # Pretend we already have 400 USDC of exposure.
    p.apply_fill("Y", Side.BUY, 800, 0.5)
    p.set_mark("Y", 0.5)
    rm = RiskManager(_cfg(max_gross_exposure_pct=50), p)
    # 50% of 1000 bankroll = 500 cap. We already have 400 → 100 room left.
    d = rm.approve(_sig(edge=300, size=1000, price=0.5))
    assert d.approved
    # sized shares = 100 USDC of room / $0.5 = 200
    assert d.sized_shares <= 200 + 1e-6


def test_daily_loss_halts_bot():
    p = Portfolio(1000)
    rm = RiskManager(_cfg(max_daily_loss_pct=1), p)
    # Simulate a loss > 1%.
    p.cash = 985
    d = rm.approve(_sig(edge=300))
    assert not d.approved
    assert rm.halted


def test_drawdown_halts_bot():
    p = Portfolio(1000)
    rm = RiskManager(_cfg(max_drawdown_pct=5), p)
    # Push peak higher, then drop.
    p.cash = 1200
    rm.tick()   # updates peak
    p.cash = 1100   # 8.3% drawdown from peak of 1200
    rm.tick()
    d = rm.approve(_sig(edge=300))
    assert not d.approved


def test_manual_unhalt():
    p = Portfolio(1000)
    rm = RiskManager(_cfg(max_daily_loss_pct=1), p)
    p.cash = 985
    rm.approve(_sig(edge=300))
    assert rm.halted
    rm.unhalt()
    assert not rm.halted
