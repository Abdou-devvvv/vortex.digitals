import pytest

from bot.models import BookLevel, Market, OrderBook


@pytest.fixture
def binary_market():
    return Market(
        condition_id="0xtest",
        slug="test-market",
        question="Will X?",
        category="Test",
        end_date_iso="2030-01-01T00:00:00Z",
        yes_token_id="YES_TOK",
        no_token_id="NO_TOK",
        liquidity_usdc=10_000,
        volume_24h_usdc=5_000,
    )


def make_book(token_id, bid, ask, size=100.0):
    return OrderBook(
        token_id=token_id,
        bids=[BookLevel(price=bid, size=size)],
        asks=[BookLevel(price=ask, size=size)],
        timestamp=1_700_000_000.0,
    )


@pytest.fixture
def make_book_fixture():
    return make_book
