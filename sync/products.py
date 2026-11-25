from __future__ import annotations

import logging

from db.intermediate import connect, execute, fetchall
from sync.client import BackendClient

logger = logging.getLogger("etl.products")

BATCH = 200


def sync_products() -> int:
    """Client intermediate PRODUCT (PROGRESSLEVEL=0) → backend → PROGRESSLEVEL=10.

    Drains all pending rows in batches of BATCH.
    """
    client = BackendClient()
    total = 0

    while True:
        with connect() as conn:
            rows = fetchall(
                conn,
                """
                SELECT TOP (?) PRODUCT_CODE, NAME, DESCRIPTION, PRICE, DISCOUNT, HOLD,
                       GAMME, FAMILLE, SOUSFAMILLE, PRODUCTSALESGROUP_CODE
                FROM PRODUCT WHERE PROGRESSLEVEL = 0
                ORDER BY PRODUCT_CODE
                """,
                (BATCH,),
            )
            if not rows:
                break

            items = [
                {
                    "product_code": r["PRODUCT_CODE"],
                    "name": r["NAME"],
                    "description": r.get("DESCRIPTION"),
                    "unit": None,
                    "gamme": r.get("GAMME"),
                    "famille": r.get("FAMILLE"),
                    "sous_famille": r.get("SOUSFAMILLE"),
                    "productsalesgroup_code": r.get("PRODUCTSALESGROUP_CODE"),
                    "society_code": None,
                    "base_price": float(r["PRICE"]) if r.get("PRICE") is not None else None,
                    "discount_rate": float(r.get("DISCOUNT") or 0),
                    "is_active": not bool(r.get("HOLD")),
                    "synced_from_intermediate": True,
                }
                for r in rows
            ]

        client.sync_products_bulk(items)

        codes = tuple(i["product_code"] for i in items)
        placeholders = ",".join("?" * len(codes))
        with connect() as conn:
            execute(
                conn,
                f"UPDATE PRODUCT SET PROGRESSLEVEL = 10 WHERE PRODUCT_CODE IN ({placeholders})",
                codes,
            )

        total += len(items)
        logger.info("Synced batch of %s products (total %s)", len(items), total)

        if len(items) < BATCH:
            break

    if total:
        logger.info("Synced %s products to backend", total)
    else:
        logger.info("No pending products (PROGRESSLEVEL=0)")
    return total
