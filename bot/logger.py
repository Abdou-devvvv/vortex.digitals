"""Central logger with rich formatting and JSON-lines file sink."""

from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path


class JsonlFileHandler(logging.Handler):
    """Append each log record as one JSON line to a file — easy to grep and replay."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("a", buffering=1)

    def emit(self, record: logging.LogRecord) -> None:
        payload = {
            "ts": record.created,
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.format(record)
        extra = getattr(record, "extra", None)
        if isinstance(extra, dict):
            payload.update(extra)
        self._fh.write(json.dumps(payload, default=str) + "\n")


def setup_logging(level: str = "INFO", jsonl_path: Path | None = None) -> None:
    root = logging.getLogger()
    root.setLevel(level.upper())
    for h in list(root.handlers):
        root.removeHandler(h)

    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-5s %(name)s | %(message)s")
    )
    root.addHandler(stream)

    if jsonl_path is not None:
        root.addHandler(JsonlFileHandler(jsonl_path))

    # Quiet down noisy third parties.
    for noisy in ("httpx", "httpcore", "web3", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def now_ts() -> float:
    return time.time()
