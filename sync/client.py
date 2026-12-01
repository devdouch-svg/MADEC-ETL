from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from config import settings

logger = logging.getLogger("etl.client")

RETRY_DELAYS = (1, 2, 4)


def _error_summary(resp: httpx.Response) -> str:
    """Describe a 4xx without logging echoed input (names, e-mails, passwords)."""
    try:
        detail = resp.json().get("detail")
    except (ValueError, AttributeError):
        return f"({len(resp.content)} bytes)"
    if isinstance(detail, list):
        errors = [
            f"{'.'.join(str(p) for p in e.get('loc', []))}: {e.get('type', '?')}"
            for e in detail[:20]
            if isinstance(e, dict)
        ]
        return "; ".join(errors) or f"({len(detail)} errors)"
    if isinstance(detail, str):
        return detail[:200]
    return f"({len(resp.content)} bytes)"


class BackendClient:
    def __init__(self) -> None:
        self.base = settings.BACKEND_URL.rstrip("/")
        self.headers = {"Authorization": f"Bearer {settings.SERVICE_TOKEN}"}

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = f"{self.base}{path}"
        last_exc: Exception | None = None
        for attempt, delay in enumerate(RETRY_DELAYS, start=1):
            try:
                with httpx.Client(timeout=60.0) as client:
                    resp = client.request(method, url, headers=self.headers, **kwargs)
                if resp.status_code >= 500 and attempt < len(RETRY_DELAYS):
                    logger.warning("Backend %s %s -> %s, retry %s", method, path, resp.status_code, attempt)
                    time.sleep(delay)
                    continue
                resp.raise_for_status()
                return resp
            except httpx.HTTPStatusError as exc:
                # 4xx = client/config error — fail fast (do not retry).
                if exc.response is not None and exc.response.status_code < 500:
                    logger.error(
                        "Backend %s %s -> %s %s",
                        method,
                        path,
                        exc.response.status_code,
                        _error_summary(exc.response),
                    )
                    raise
                last_exc = exc
                logger.warning("Backend %s %s failed (attempt %s): %s", method, path, attempt, exc)
                if attempt < len(RETRY_DELAYS):
                    time.sleep(delay)
            except Exception as exc:
                last_exc = exc
                logger.warning("Backend %s %s failed (attempt %s): %s", method, path, attempt, exc)
                if attempt < len(RETRY_DELAYS):
                    time.sleep(delay)
        raise RuntimeError(f"Backend request failed: {method} {path}") from last_exc

    def health(self) -> dict:
        return self._request("GET", "/sync/health").json()

    def sync_products_bulk(self, items: list[dict]) -> dict:
        return self._request("POST", "/sync/products/bulk", json={"items": items}).json()

    def sync_users_bulk(self, items: list[dict]) -> dict:
        return self._request("POST", "/sync/users/bulk", json={"items": items}).json()

    def pending_orders(self) -> list[dict]:
        """Orders waiting for ETL.

        New mobile orders arrive as pending and go straight to this queue
        (no admin validate step). validated may still appear for legacy rows.
        """
        data = self._request("GET", "/sync/orders/pending").json()
        return list(data or [])

    def order_by_code(self, code: str) -> dict:
        return self._request("GET", "/sync/orders/by-code", params={"code": code}).json()

    def push_order(self, order_id: int) -> dict:
        return self._request("POST", f"/sync/orders/{order_id}/push").json()

    def update_order_status(self, order_id: int, status: str, notes: str | None = None) -> dict:
        body: dict[str, Any] = {"status": status}
        if notes is not None:
            body["notes"] = notes
        return self._request("PATCH", f"/sync/orders/{order_id}/status", json=body).json()

    def update_order_bl(self, order_id: int, lines: list[dict], bl_amount: float) -> dict:
        return self._request(
            "PATCH",
            f"/sync/orders/{order_id}/bl",
            json={"lines": lines, "bl_amount": bl_amount},
        ).json()
