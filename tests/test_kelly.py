import pytest

from bot.risk.kelly import fractional_kelly_size


def test_kelly_zero_edge_no_stake():
    assert fractional_kelly_size(
        edge_bps=0, price=0.5, bankroll_usdc=1000, kelly_fraction=0.25
    ) == 0


def test_kelly_negative_price_no_stake():
    assert fractional_kelly_size(
        edge_bps=100, price=0.0, bankroll_usdc=1000, kelly_fraction=0.25
    ) == 0


def test_kelly_positive_edge_gives_positive_stake():
    stake = fractional_kelly_size(
        edge_bps=200, price=0.5, bankroll_usdc=1000, kelly_fraction=0.25
    )
    assert stake > 0
    # Fractional Kelly at 0.25 with 2% edge should stake a modest amount.
    assert stake < 200


def test_kelly_respects_max_position():
    stake = fractional_kelly_size(
        edge_bps=5000, price=0.5, bankroll_usdc=1_000_000,
        kelly_fraction=1.0, max_position_usdc=50,
    )
    assert stake == 50


def test_kelly_scales_with_bankroll():
    small = fractional_kelly_size(edge_bps=300, price=0.4,
                                  bankroll_usdc=100, kelly_fraction=0.25)
    big = fractional_kelly_size(edge_bps=300, price=0.4,
                                bankroll_usdc=1000, kelly_fraction=0.25)
    assert big == pytest.approx(small * 10)
