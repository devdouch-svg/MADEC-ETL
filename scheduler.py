from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from config import settings
from sync import orders, products, users

logger = logging.getLogger("etl.scheduler")


def run_users_sync() -> None:
    logger.info("=== Users sync start ===")
    try:
        users.sync_users()
    except Exception:
        logger.exception("Users sync failed")
    logger.info("=== Users sync end ===")


def run_products_sync() -> None:
    logger.info("=== Products sync start ===")
    try:
        products.sync_products()
    except Exception:
        logger.exception("Products sync failed")
    logger.info("=== Products sync end ===")


def run_orders_sync() -> None:
    logger.info("=== Orders sync start ===")
    try:
        orders.sync_orders()
    except Exception:
        logger.exception("Orders sync failed")
    logger.info("=== Orders sync end ===")


def run_sync() -> None:
    run_users_sync()
    run_products_sync()
    run_orders_sync()


def start_scheduler() -> None:
    scheduler = BlockingScheduler(timezone="UTC")

    scheduler.add_job(
        run_sync,
        IntervalTrigger(minutes=settings.SYNC_INTERVAL_MINUTES),
        id="sync_interval",
    )

    if settings.RUN_ON_START:
        run_sync()

    logger.info(
        "Scheduler started — users, products and orders every %s min",
        settings.SYNC_INTERVAL_MINUTES,
    )
    scheduler.start()
