from enum import Enum
from typing import Protocol
from urllib.parse import urlparse

import httpx

from src.agents.safety_guard import RiskCategory


class AlertOutcome(str, Enum):
    SENT = "sent"
    FAILED = "failed"
    NOT_CONFIGURED = "not_configured"


class UnconfiguredCoordinatorAlerter:
    """Explicit local-development adapter; it never claims an alert was sent."""

    def alert(
        self,
        *,
        region: str,
        categories: tuple[RiskCategory, ...],
    ) -> AlertOutcome:
        _ = (region, categories)
        return AlertOutcome.NOT_CONFIGURED


class AlertHttpClient(Protocol):
    def post(self, url: str, *, json: dict, headers: dict, timeout: float):
        """POST a bounded coordinator alert."""


class HttpCoordinatorAlerter:
    def __init__(
        self,
        *,
        url: str | None,
        token: str | None,
        client: AlertHttpClient | None = None,
    ) -> None:
        self._url = url
        self._token = token
        self._client = client or httpx.Client()
        self._owns_client = client is None

    def alert(
        self,
        *,
        region: str,
        categories: tuple[RiskCategory, ...],
    ) -> AlertOutcome:
        if not self._url or not self._token:
            return AlertOutcome.NOT_CONFIGURED
        parsed = urlparse(self._url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Coordinator alert URL must be a valid HTTPS URL.")
        if not region.strip() or not categories:
            raise ValueError("Coordinator alerts require a region and risk category.")

        payload = {
            "region": region,
            "risk_categories": sorted({category.value for category in categories}),
        }
        try:
            response = self._client.post(
                self._url,
                json=payload,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=3.0,
            )
        except httpx.HTTPError:
            return AlertOutcome.FAILED
        if 200 <= response.status_code < 300:
            return AlertOutcome.SENT
        return AlertOutcome.FAILED

    def close(self) -> None:
        if self._owns_client and isinstance(self._client, httpx.Client):
            self._client.close()
