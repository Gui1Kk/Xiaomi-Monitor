from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from xiaomi_mesh_monitor.app.paths import log_dir

LOG_NAMES = ("application", "discovery", "api", "thermal")


class SensitiveDataFilter(logging.Filter):
    """Last-resort redaction; callers must still avoid logging credentials."""

    _blocked = (
        "password",
        "passwd",
        "stok",
        "cookie",
        "authorization",
        "sysauth",
        "private key",
    )
    _exc_formatter = logging.Formatter()

    def filter(self, record: logging.LogRecord) -> bool:
        parts = [record.getMessage()]
        if record.exc_info:
            parts.append(self._exc_formatter.formatException(record.exc_info))
        if record.exc_text:
            parts.append(str(record.exc_text))
        combined = "\n".join(parts).lower()
        return not any(key in combined for key in self._blocked)


def configure_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for third_party in ("httpx", "httpcore"):
        logging.getLogger(third_party).setLevel(logging.WARNING)
    if root.handlers:
        return

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%S"
    )
    target = log_dir()
    for name in LOG_NAMES:
        handler = RotatingFileHandler(
            target / f"{name}.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(formatter)
        handler.addFilter(SensitiveDataFilter())
        if name == "application":
            root.addHandler(handler)
        else:
            logger = logging.getLogger(f"xiaomi_mesh_monitor.{name}")
            logger.propagate = False
            logger.setLevel(logging.INFO)
            logger.addHandler(handler)
