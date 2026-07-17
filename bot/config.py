"""Typed configuration loaded from YAML + environment."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator


class RiskConfig(BaseModel):
    bankroll_usdc: float = Field(gt=0)
    max_position_usdc: float = Field(gt=0)
    max_gross_exposure_pct: float = Field(gt=0, le=100)
    max_daily_loss_pct: float = Field(gt=0, le=100)
    max_drawdown_pct: float = Field(gt=0, le=100)
    kelly_fraction: float = Field(gt=0, le=1)
    min_edge_bps: float = Field(ge=0)
    fee_bps: float = Field(ge=0)
    slippage_bps: float = Field(ge=0)


class MarketFilterConfig(BaseModel):
    min_liquidity_usdc: float = 0
    min_volume_24h_usdc: float = 0
    min_hours_to_close: float = 0
    max_hours_to_close: float = 10_000
    exclude_categories: list[str] = []
    include_only: list[str] = []


class ArbitrageConfig(BaseModel):
    enabled: bool = True
    min_profit_bps: float = 40
    max_size_usdc: float = 25.0
    take_only: bool = True


class MarketMakerConfig(BaseModel):
    enabled: bool = True
    target_spread_bps: float = 200
    min_spread_bps: float = 80
    max_inventory_usdc: float = 15.0
    inventory_skew_bps: float = 300
    requote_threshold_bps: float = 20
    fair_value_source: Literal["midpoint", "vwap", "ewma"] = "midpoint"


class MeanReversionConfig(BaseModel):
    enabled: bool = False
    lookback_min: int = 60
    z_entry: float = 2.0
    z_exit: float = 0.5
    max_size_usdc: float = 10.0
    stop_loss_bps: float = 500


class StrategiesConfig(BaseModel):
    arbitrage: ArbitrageConfig = ArbitrageConfig()
    market_maker: MarketMakerConfig = MarketMakerConfig()
    mean_reversion: MeanReversionConfig = MeanReversionConfig()


class Config(BaseModel):
    mode: Literal["dry_run", "live"] = "dry_run"
    poll_interval_sec: float = Field(default=5.0, gt=0)
    log_level: str = "INFO"
    risk: RiskConfig
    market_filter: MarketFilterConfig = MarketFilterConfig()
    strategies: StrategiesConfig = StrategiesConfig()

    # Secrets — loaded from env, not YAML.
    private_key: str | None = None
    proxy_address: str | None = None
    clob_url: str = "https://clob.polymarket.com"
    gamma_url: str = "https://gamma-api.polymarket.com"
    api_key: str | None = None
    api_secret: str | None = None
    api_passphrase: str | None = None

    @model_validator(mode="after")
    def _check_live_requires_key(self) -> "Config":
        if self.mode == "live" and not self.private_key:
            raise ValueError(
                "mode=live requires POLYMARKET_PRIVATE_KEY in the environment"
            )
        return self


def _load_env() -> None:
    """Best-effort .env loader — no hard dep on python-dotenv at import time."""
    env_path = Path(".env")
    if not env_path.exists():
        return
    for raw in env_path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        # Don't clobber a value already in the real environment.
        os.environ.setdefault(key.strip(), value.strip().strip("'").strip('"'))


def load_config(path: str | Path = "config.yaml") -> Config:
    _load_env()

    path = Path(path)
    if not path.exists():
        # Fall back to the shipped example so `pytest` and `--help` still work.
        path = Path("config.example.yaml")
    data = yaml.safe_load(path.read_text()) or {}

    data["private_key"] = os.environ.get("POLYMARKET_PRIVATE_KEY") or None
    data["proxy_address"] = os.environ.get("POLYMARKET_PROXY_ADDRESS") or None
    data["clob_url"] = os.environ.get(
        "POLYMARKET_CLOB_URL", data.get("clob_url", "https://clob.polymarket.com")
    )
    data["gamma_url"] = os.environ.get(
        "POLYMARKET_GAMMA_URL",
        data.get("gamma_url", "https://gamma-api.polymarket.com"),
    )
    data["api_key"] = os.environ.get("POLYMARKET_API_KEY") or None
    data["api_secret"] = os.environ.get("POLYMARKET_API_SECRET") or None
    data["api_passphrase"] = os.environ.get("POLYMARKET_API_PASSPHRASE") or None

    return Config.model_validate(data)
