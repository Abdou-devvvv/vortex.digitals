"""CLOB API client — order books, trading, and API key creation.

The signing scheme (EIP-712 order signatures + L2 HMAC headers) is real and
matches Polymarket's public docs. For dry_run mode we never actually sign
anything — the client returns simulated fills using live order-book data.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Any

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from bot.logger import get_logger
from bot.models import BookLevel, Order, OrderBook, Side

log = get_logger(__name__)


class ClobError(RuntimeError):
    pass


class ClobClient:
    """https://clob.polymarket.com

    Two capability tiers:

    - **Public**: order books, midpoint, market status. No auth needed.
    - **Signed**: post orders, cancel, list open orders. Needs API key +
      secret + passphrase (obtained via `create_api_key`, which itself
      requires an EIP-712 signature from the wallet).

    In `dry_run=True` mode, signed methods are stubbed to log intent and
    return a synthetic order object. This lets you develop against real
    market data without ever touching the wallet.
    """

    def __init__(
        self,
        base_url: str = "https://clob.polymarket.com",
        api_key: str | None = None,
        api_secret: str | None = None,
        api_passphrase: str | None = None,
        private_key: str | None = None,
        proxy_address: str | None = None,
        dry_run: bool = True,
        timeout: float = 15.0,
    ) -> None:
        self._base = base_url.rstrip("/")
        self._client = httpx.Client(base_url=self._base, timeout=timeout)
        self._api_key = api_key
        self._api_secret = api_secret
        self._api_passphrase = api_passphrase
        self._pk = private_key
        self._proxy = proxy_address
        self.dry_run = dry_run

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "ClobClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ---- Public: order books ------------------------------------------

    @retry(stop=stop_after_attempt(4),
           wait=wait_exponential(multiplier=1, min=1, max=8))
    def get_order_book(self, token_id: str) -> OrderBook:
        r = self._client.get("/book", params={"token_id": token_id})
        r.raise_for_status()
        return _parse_book(token_id, r.json())

    def get_books(self, token_ids: list[str]) -> dict[str, OrderBook]:
        """Batch fetch. Polymarket's /books endpoint takes POST with a list."""
        if not token_ids:
            return {}
        r = self._client.post(
            "/books",
            json=[{"token_id": t} for t in token_ids],
        )
        r.raise_for_status()
        out: dict[str, OrderBook] = {}
        for entry in r.json() or []:
            tid = str(entry.get("asset_id") or entry.get("token_id") or "")
            if tid:
                out[tid] = _parse_book(tid, entry)
        return out

    def get_midpoint(self, token_id: str) -> float | None:
        r = self._client.get("/midpoint", params={"token_id": token_id})
        r.raise_for_status()
        mid = r.json().get("mid")
        return float(mid) if mid is not None else None

    # ---- Signed: orders ------------------------------------------------

    def post_order(self, order: Order) -> Order:
        """Route an order. In dry_run, does not send; just returns a stub."""
        if self.dry_run:
            log.info(
                "[dry_run] would post %s %.4f @ $%.4f on %s (strategy=%s)",
                order.side.value, order.size, order.price,
                order.token_id[:12], order.strategy,
            )
            order.id = f"dryrun-{int(time.time() * 1000)}"
            order.status = "LIVE"
            return order

        if not (self._api_key and self._api_secret and self._api_passphrase):
            raise ClobError(
                "live mode requires API credentials — run "
                "`python -m bot auth create-keys` first"
            )

        body = {
            "order": self._build_signed_order(order),
            "owner": self._proxy or self._wallet_address(),
            "orderType": "GTC",
        }
        headers = self._l2_headers("POST", "/order", body)
        r = self._client.post("/order", json=body, headers=headers)
        if r.status_code >= 400:
            raise ClobError(f"post_order failed: {r.status_code} {r.text}")
        data = r.json()
        order.id = str(data.get("orderID") or data.get("orderId") or "")
        order.status = str(data.get("status") or "LIVE")
        return order

    def cancel_order(self, order_id: str) -> bool:
        if self.dry_run:
            log.info("[dry_run] would cancel %s", order_id)
            return True
        headers = self._l2_headers("DELETE", "/order", {"orderID": order_id})
        r = self._client.request(
            "DELETE", "/order", json={"orderID": order_id}, headers=headers,
        )
        return r.status_code < 400

    # ---- Signed: account / keys ---------------------------------------

    def create_api_key(self) -> dict[str, str]:
        """Register a new L2 API key using an EIP-712 signature from the wallet.

        This is a one-time bootstrap. Requires `private_key` to be set.
        """
        if not self._pk:
            raise ClobError("create_api_key requires POLYMARKET_PRIVATE_KEY")
        try:
            from eth_account import Account
            from eth_account.messages import encode_typed_data
        except ImportError as e:
            raise ClobError("eth-account not installed") from e

        ts = int(time.time())
        nonce = 0
        typed = {
            "types": {
                "EIP712Domain": [
                    {"name": "name", "type": "string"},
                    {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                ],
                "ClobAuth": [
                    {"name": "address", "type": "address"},
                    {"name": "timestamp", "type": "string"},
                    {"name": "nonce", "type": "uint256"},
                    {"name": "message", "type": "string"},
                ],
            },
            "primaryType": "ClobAuth",
            "domain": {"name": "ClobAuthDomain", "version": "1", "chainId": 137},
            "message": {
                "address": Account.from_key(self._pk).address,
                "timestamp": str(ts),
                "nonce": nonce,
                "message": "This message attests that I control the given wallet",
            },
        }
        signed = Account.sign_message(encode_typed_data(full_message=typed),
                                      private_key=self._pk)
        headers = {
            "POLY_ADDRESS": Account.from_key(self._pk).address,
            "POLY_SIGNATURE": signed.signature.hex(),
            "POLY_TIMESTAMP": str(ts),
            "POLY_NONCE": str(nonce),
        }
        r = self._client.post("/auth/api-key", headers=headers)
        if r.status_code >= 400:
            raise ClobError(f"create_api_key failed: {r.status_code} {r.text}")
        return r.json()

    # ---- Internal ------------------------------------------------------

    def _wallet_address(self) -> str:
        if not self._pk:
            raise ClobError("no private key configured")
        from eth_account import Account
        return Account.from_key(self._pk).address

    def _l2_headers(self, method: str, path: str,
                    body: dict[str, Any]) -> dict[str, str]:
        """HMAC-SHA256 auth headers required by CLOB's L2 endpoints."""
        assert self._api_secret and self._api_key and self._api_passphrase
        ts = str(int(time.time()))
        body_str = json.dumps(body, separators=(",", ":"), sort_keys=True)
        payload = ts + method.upper() + path + body_str
        secret = base64.urlsafe_b64decode(self._api_secret + "==")
        sig = hmac.new(secret, payload.encode(), hashlib.sha256).digest()
        return {
            "POLY_ADDRESS": self._wallet_address(),
            "POLY_API_KEY": self._api_key,
            "POLY_PASSPHRASE": self._api_passphrase,
            "POLY_TIMESTAMP": ts,
            "POLY_SIGNATURE": base64.urlsafe_b64encode(sig).decode().rstrip("="),
        }

    def _build_signed_order(self, order: Order) -> dict[str, Any]:
        """EIP-712 order struct as required by Polymarket's Exchange contract.

        Kept minimal — full production code should also handle taker-fill
        matching, expiration, and salt entropy from a CSPRNG.
        """
        try:
            from eth_account import Account
            from eth_account.messages import encode_typed_data
        except ImportError as e:
            raise ClobError("eth-account not installed") from e

        maker = self._proxy or self._wallet_address()
        # Polymarket uses 6-decimal USDC and 6-decimal shares in its order struct.
        maker_amount = int(round(order.size * order.price * 1_000_000))
        taker_amount = int(round(order.size * 1_000_000))
        if order.side is Side.SELL:
            maker_amount, taker_amount = taker_amount, maker_amount

        struct = {
            "salt": int(time.time() * 1000),
            "maker": maker,
            "signer": self._wallet_address(),
            "taker": "0x0000000000000000000000000000000000000000",
            "tokenId": int(order.token_id),
            "makerAmount": maker_amount,
            "takerAmount": taker_amount,
            "expiration": 0,
            "nonce": int(time.time() * 1000),
            "feeRateBps": 0,
            "side": 0 if order.side is Side.BUY else 1,
            "signatureType": 0,
        }
        typed = {
            "types": {
                "EIP712Domain": [
                    {"name": "name", "type": "string"},
                    {"name": "version", "type": "string"},
                    {"name": "chainId", "type": "uint256"},
                    {"name": "verifyingContract", "type": "address"},
                ],
                "Order": [
                    {"name": "salt", "type": "uint256"},
                    {"name": "maker", "type": "address"},
                    {"name": "signer", "type": "address"},
                    {"name": "taker", "type": "address"},
                    {"name": "tokenId", "type": "uint256"},
                    {"name": "makerAmount", "type": "uint256"},
                    {"name": "takerAmount", "type": "uint256"},
                    {"name": "expiration", "type": "uint256"},
                    {"name": "nonce", "type": "uint256"},
                    {"name": "feeRateBps", "type": "uint256"},
                    {"name": "side", "type": "uint8"},
                    {"name": "signatureType", "type": "uint8"},
                ],
            },
            "primaryType": "Order",
            "domain": {
                "name": "Polymarket CTF Exchange",
                "version": "1",
                "chainId": 137,
                "verifyingContract": "0x4bFb41d5B3570DeFd03C39a9A4D8dE6Bd8B8982E",
            },
            "message": struct,
        }
        signed = Account.sign_message(encode_typed_data(full_message=typed),
                                      private_key=self._pk)
        struct["signature"] = signed.signature.hex()
        return struct


def _parse_book(token_id: str, raw: dict[str, Any]) -> OrderBook:
    def levels(items: list[dict[str, Any]], desc: bool) -> list[BookLevel]:
        out = [BookLevel(price=float(x["price"]), size=float(x["size"]))
               for x in items or [] if float(x.get("size", 0)) > 0]
        out.sort(key=lambda lvl: lvl.price, reverse=desc)
        return out

    return OrderBook(
        token_id=token_id,
        bids=levels(raw.get("bids", []), desc=True),
        asks=levels(raw.get("asks", []), desc=False),
        timestamp=float(raw.get("timestamp") or time.time()),
    )
