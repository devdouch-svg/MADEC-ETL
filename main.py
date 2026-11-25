from __future__ import annotations

import logging
import sys

from config import settings
from db.intermediate import ensure_schema
from scheduler import start_scheduler
from sync.client import BackendClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger("etl.main")


def main() -> None:
    if not settings.SERVICE_TOKEN:
        logger.error("SERVICE_TOKEN is required — copy from backend Sync ETL page or ETL_SERVICE_TOKEN secret")
        sys.exit(1)

    logger.info("My Madec products ETL starting — backend %s", settings.BACKEND_URL)

    if settings.BACKEND_URL.startswith("http://") and not any(
        h in settings.BACKEND_URL for h in ("localhost", "127.0.0.1")
    ):
        logger.warning(
            "SECURITY: BACKEND_URL uses plain HTTP to a remote host — the service token "
            "is transmitted in clear. Use HTTPS in production."
        )

    ensure_schema()

    try:
        health = BackendClient().health()
        logger.info("Backend sync health: %s", health)
    except Exception as exc:
        logger.error("Cannot reach backend sync API: %s", exc)
        sys.exit(1)

    start_scheduler()


if __name__ == "__main__":
    main()
