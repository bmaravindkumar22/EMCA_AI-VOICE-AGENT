"""Errors raised when a real dependency fails. Nothing substitutes a fake result for them."""

from __future__ import annotations

import logging

logger = logging.getLogger("emca")


class ProviderError(RuntimeError):
    """A call to an external service (Sarvam, AWS, Exotel, dispatch-api) failed."""

    def __init__(self, service: str, detail: str) -> None:
        super().__init__(f"{service}: {detail}")
        self.service = service
        self.detail = detail


class ConfigError(RuntimeError):
    """Required settings are missing; the server must not start."""
