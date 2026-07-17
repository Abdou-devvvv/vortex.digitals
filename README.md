# Vortex — Polymarket Trading Bot

Automated trading bot for [Polymarket](https://polymarket.com) prediction
markets. Hunts for **real mathematical edges** — arbitrage, market-making
spreads, mean reversion — while keeping losses small through strict risk
controls.

> **Reality check.** No bot can guarantee profit on every trade. Anyone
> selling that is lying. What this bot *does* do is (a) only take trades where
> the math shows positive expected value after fees/slippage, (b) size those
> trades by a fractional Kelly criterion, and (c) shut itself off if daily
> losses or drawdown breach the limits you set in `config.yaml`. Over time, an
> edge + discipline is what actually compounds.

## Default mode: arbitrage only (the "obvious safe take")

Out of the box, only the **arbitrage** strategy is enabled. That's the one
where the math actually guarantees "profit or nothing" — you buy YES + NO
for less than $1, and whichever side settles pays $1 back. The only failure
mode is a leg not filling, which the take-only implementation minimizes.

Market making and mean reversion have real downside (adverse selection,
trend continuation) and can lose money on any given day. They're wired up
and tested, but ship **disabled** in `config.example.yaml`. Turn them on
only after a full dry_run session convinces you they'd add value on the
markets *you* care about — and even then, expect losing days.

The obvious take is the sensible one. Fewer trades, tiny downside.

---

## What it trades

| Strategy       | Edge                                                                    | Loss profile                                                             |
| -------------- | ----------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| Arbitrage      | Buy YES + NO on the same market for < $1 total                          | Near-zero when it fires (only risk is a leg not filling — take-only)     |
| Market maker   | Post both sides of the book, earn the spread, rotate inventory          | Bounded by inventory cap + skew — worst case pays a small taker exit    |
| Mean reversion | Fade multi-sigma moves in liquid markets                                | Cut by hard stop-loss in bps — never more than `stop_loss_bps` per trade |

All three respect the global risk manager: bankroll cap, per-position cap,
gross-exposure cap, daily-loss circuit breaker, drawdown circuit breaker.

## Install

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Configure

```bash
cp .env.example .env           # fill in your Polygon private key
cp config.example.yaml config.yaml   # tune risk + strategies
```

Fund the wallet with USDC on Polygon and complete Polymarket's contract
approvals from the UI once (it's a one-time on-chain thing).

Then create CLOB API keys:

```bash
python -m bot auth create-keys      # writes API creds back to .env
```

## Run

```bash
# Paper trade — no real orders, but real market data & real PnL accounting.
python -m bot run --mode dry_run

# Backtest against a saved snapshot of order books.
python -m bot backtest --data data/snapshot.jsonl --days 30

# Go live (only after dry_run looks good).
python -m bot run --mode live
```

## Layout

```
bot/
  clients/       # Polymarket Gamma (metadata) + CLOB (trading) HTTP clients
  strategies/    # arbitrage, market_maker, mean_reversion
  risk/          # bankroll manager, Kelly sizer, circuit breakers
  execution/     # order router, portfolio/PnL tracker
  backtest/      # historical replay engine
  cli.py         # `python -m bot ...` entrypoint
tests/           # pytest suite (unit tests on the pure math)
```

## Safety notes

- The bot defaults to `dry_run`. **Do not switch to `live` without watching a
  dry run for at least a full session first.** The output tells you exactly
  which trades it would have placed.
- Circuit breakers are enforced *before* order submission, not after.
- Every strategy has a `min_edge_bps` gate — trades with less than the
  configured edge are silently skipped, even if they look "close enough."
- Private keys live in `.env`, which is gitignored. Never paste your key
  anywhere else.

## Testing

```bash
pytest -q
```

The pure-math paths (arb detection, Kelly sizing, risk limits, MM quoting) are
unit-tested. The network layer is designed for easy mocking — see
`tests/test_arbitrage.py` for the pattern.
