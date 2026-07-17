"""Vortex CLI. Run via `python -m bot ...`."""

from __future__ import annotations

from pathlib import Path

import typer

from bot.backtest.engine import BacktestEngine
from bot.clients.clob import ClobClient
from bot.config import load_config
from bot.logger import get_logger, setup_logging
from bot.runner import Runner

app = typer.Typer(add_completion=False, help="Vortex Polymarket trading bot")
auth_app = typer.Typer(help="Wallet / API key operations")
app.add_typer(auth_app, name="auth")

log = get_logger("cli")


@app.command()
def run(
    config: Path = typer.Option(Path("config.yaml"), "--config", "-c"),
    mode: str = typer.Option(None, help="Override config.mode (dry_run|live)"),
    max_ticks: int = typer.Option(None, "--max-ticks",
                                  help="Stop after N tick loops (useful for CI)"),
) -> None:
    """Run the live/dry-run loop."""
    cfg = load_config(config)
    if mode:
        cfg.mode = mode  # type: ignore[assignment]
    setup_logging(cfg.log_level, Path("logs/vortex.jsonl"))

    if cfg.mode == "live":
        typer.confirm(
            "You are about to run in LIVE mode. Real money will be at risk. "
            "Continue?",
            abort=True,
        )

    runner = Runner(cfg)
    runner.run_forever(stop_after_ticks=max_ticks)


@app.command()
def backtest(
    data: Path = typer.Argument(..., help="Path to snapshot JSONL"),
    config: Path = typer.Option(Path("config.yaml"), "--config", "-c"),
) -> None:
    """Replay a JSONL snapshot file through the strategy stack."""
    cfg = load_config(config)
    setup_logging(cfg.log_level, Path("logs/backtest.jsonl"))
    if not data.exists():
        typer.echo(f"snapshot not found: {data}", err=True)
        raise typer.Exit(2)
    engine = BacktestEngine(cfg)
    result = engine.run(data)
    typer.echo("---- Backtest result ----")
    for k, v in result.items():
        typer.echo(f"  {k:>26s}: {v}")


@auth_app.command("create-keys")
def create_keys(
    config: Path = typer.Option(Path("config.yaml"), "--config", "-c"),
) -> None:
    """Register new CLOB API credentials and print them for you to save in .env."""
    cfg = load_config(config)
    setup_logging(cfg.log_level)
    if not cfg.private_key:
        typer.echo("POLYMARKET_PRIVATE_KEY not set in environment/.env", err=True)
        raise typer.Exit(2)
    clob = ClobClient(
        base_url=cfg.clob_url,
        private_key=cfg.private_key,
        proxy_address=cfg.proxy_address,
        dry_run=False,
    )
    keys = clob.create_api_key()
    typer.echo("Add these to your .env — DO NOT check them in:\n")
    typer.echo(f"POLYMARKET_API_KEY={keys.get('apiKey', '')}")
    typer.echo(f"POLYMARKET_API_SECRET={keys.get('secret', '')}")
    typer.echo(f"POLYMARKET_API_PASSPHRASE={keys.get('passphrase', '')}")


if __name__ == "__main__":
    app()
