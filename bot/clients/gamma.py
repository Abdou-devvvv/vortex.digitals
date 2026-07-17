"""Gamma API client — Polymarket's read-only market metadata service."""

from __future__ import annotations

import json
from typing import Any, Iterable

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from bot.logger import get_logger
from bot.models import Market

log = get_logger(__name__)


class GammaClient:
    """Wraps https://gamma-api.polymarket.com.

    Gamma is the source of truth for *what markets exist*. Order books come
    from the CLOB. Gamma answers slug lookups, event/market listings,
    end-dates, and (for binaries) the pair of ERC-1155 token ids that make
    up the YES/NO tokens.
    """

    def __init__(self, base_url: str = "https://gamma-api.polymarket.com",
                 timeout: float = 15.0) -> None:
        self._base = base_url.rstrip("/")
        self._client = httpx.Client(base_url=self._base, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "GammaClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @retry(stop=stop_after_attempt(4),
           wait=wait_exponential(multiplier=1, min=1, max=8))
    def _get(self, path: str, **params: Any) -> Any:
        r = self._client.get(path, params={k: v for k, v in params.items()
                                           if v is not None})
        r.raise_for_status()
        return r.json()

    # ---- Market listing -------------------------------------------------

    def list_active_markets(self, limit: int = 200,
                            offset: int = 0) -> list[Market]:
        """Fetch open, tradable binary markets."""
        raw = self._get(
            "/markets",
            active=True,
            closed=False,
            archived=False,
            limit=limit,
            offset=offset,
        )
        return list(_parse_markets(raw))

    def get_market_by_slug(self, slug: str) -> Market | None:
        raw = self._get("/markets", slug=slug, limit=1)
        markets = list(_parse_markets(raw))
        return markets[0] if markets else None


def _parse_markets(raw: Any) -> Iterable[Market]:
    if isinstance(raw, dict) and "data" in raw:
        raw = raw["data"]
    if not isinstance(raw, list):
        return
    for m in raw:
        market = _parse_market(m)
        if market is not None:
            yield market


def _parse_market(m: dict[str, Any]) -> Market | None:
    """Turn one Gamma market dict into our internal Market.

    Gamma returns `clobTokenIds` as a JSON-encoded string of `[yes, no]`
    for binary markets. If the shape isn't a binary we skip it — the bot
    only trades YES/NO markets today.
    """
    try:
        token_ids_raw = m.get("clobTokenIds") or m.get("clob_token_ids")
        if isinstance(token_ids_raw, str):
            token_ids = json.loads(token_ids_raw)
        else:
            token_ids = token_ids_raw or []
        if not isinstance(token_ids, list) or len(token_ids) != 2:
            return None

        yes_id, no_id = str(token_ids[0]), str(token_ids[1])

        return Market(
            condition_id=str(m.get("conditionId") or m.get("condition_id") or ""),
            slug=str(m.get("slug", "")),
            question=str(m.get("question", "")),
            category=str(m.get("category", "") or ""),
            end_date_iso=str(m.get("endDate") or m.get("end_date_iso") or ""),
            yes_token_id=yes_id,
            no_token_id=no_id,
            liquidity_usdc=float(m.get("liquidity") or 0),
            volume_24h_usdc=float(m.get("volume24hr") or m.get("volume24Hr") or 0),
            active=bool(m.get("active", True)),
            closed=bool(m.get("closed", False)),
        )
    except (KeyError, TypeError, ValueError) as e:
        log.debug("skipping unparseable market: %s", e)
        return None
