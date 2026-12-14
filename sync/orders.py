from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any

from db.intermediate import connect, execute, fetchall
from sync.client import BackendClient

logger = logging.getLogger("etl.orders")

# New mobile flow uses pending only. validated is accepted for legacy backlog.
INBOUND_STATUSES = {"pending", "validated"}

# Assabil PROGRESSLEVEL handshake (only these 4 values are valid in their UI):
#   0  = New Assabil      → ETL wrote the order, Assabil must import it
#  10  = SYNC Assabil     → Assabil imported / acknowledged
#  20  = new Mymadec      → Assabil has status/BL updates for My Madec
#  30  = Sync Mymadec     → ETL pushed those updates to the backend
PROGRESS_NEW_ASSABIL = 0
PROGRESS_SYNC_ASSABIL = 10
PROGRESS_NEW_MYMADEC = 20
PROGRESS_SYNC_MYMADEC = 30

# Assabil French (or English) SORDER_STATUS → backend English status.
# PROGRESSLEVEL is independent of this map (handshake above).
ASSABIL_STATUS_MAP: dict[str, str] = {
    "traitement en cours": "processing",
    "en cours de preparation": "processing",
    "en cours de préparation": "processing",
    "commande prete a recuperer": "ready",
    "commande prête à récupérer": "ready",
    "commande annule": "cancelled",
    "commande annulé": "cancelled",
    "commande annulee": "cancelled",
    "commande annulée": "cancelled",
    # Assabil "picked up" (doc + client row SMD_000015_FOOD)
    "commande recupere": "delivered",
    "commande récupéré": "delivered",
    "commande recuperee": "delivered",
    "commande récupérée": "delivered",
    "processing": "processing",
    "ready": "ready",
    "delivered": "delivered",
    "cancelled": "cancelled",
}


_DAMAGED_PICKED_UP = re.compile(r"^(?:commande )?r\S{1,3}cup\S{1,3}r\S{0,4}$")


def _parse_dt(value: str | None) -> datetime:
    if not value:
        return datetime.now()
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _num(value: Any) -> float:
    return float(value or 0)


def _text(value: Any, fallback: str = "") -> str:
    text = "" if value is None else str(value).strip()
    return text or fallback


def _normalize_status(value: Any) -> str:
    # NFKD also covers accents stored as separate combining characters.
    decomposed = unicodedata.normalize("NFKD", _text(value).casefold())
    text = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    text = " ".join(text.split())
    # "récupéré" whose accents were damaged by the DB code page ("r?cup?r?", "rÃ©cupÃ©rÃ©")
    return _DAMAGED_PICKED_UP.sub("commande recupere", text)


def resolve_assabil_status(status: Any) -> str | None:
    """Return backend English status for an Assabil/local status label."""
    raw = _text(status)
    if not raw:
        return None
    for key in (raw, raw.casefold(), _normalize_status(raw)):
        mapped = ASSABIL_STATUS_MAP.get(key)
        if mapped:
            return mapped
    return None


def bl_payload(order: dict, lines: list[dict]) -> dict:
    """Body for PATCH /sync/orders/{id}/bl."""
    return {
        "bl_amount": _num(order.get("BL_AMOUNT")),
        "lines": [
            {
                "product_code": line["PRODUCT_CODE"],
                "bl_quantity": _num(line.get("BL_QUANTITY")),
            }
            for line in lines
        ],
    }


def _insert_order(conn, order: dict) -> int:
    """Write a backend order for Assabil import.

    PROGRESSLEVEL stays 0 on header and lines so Assabil can pick the new
    demande up and later move it to 10 from their interface.
    """
    # SORDER.LOGIN is Assabil's USER_LOGIN; the matricule is not unique.
    login = _text(
        order.get("user_login"),
        _text(order.get("user_matricule"), _text(order.get("user_id"), "unknown")),
    )
    code = _text(order["sorder_code"])[:100]
    now = datetime.now()
    inserted = fetchall(
        conn,
        """
        INSERT INTO SORDER (
            SORDER_CODE, LOGIN, AGENCE, THEDATE, PRODUCTSALESGROUP_CODE,
            AMOUNT, PROGRESSLEVEL, DUEAMOUNT, FIXEDTAX, BL_AMOUNT,
            SORDER_STATUS, LASTUPDATE, DISCOUNT
        )
        OUTPUT INSERTED.ID
        VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, 0, ?, ?, ?)
        """,
        (
            code,
            login[:100],
            _text(order.get("agence"), "0")[:100],
            _parse_dt(order.get("created_at")),
            _text(order.get("productsalesgroup_code"))[:100],
            _num(order.get("amount")),
            _num(order.get("dueamount")),
            _num(order.get("fixedtax")),
            _text(order.get("sorder_status"), "pending")[:50],
            now,
            _num(order.get("discount_total")),
        ),
    )
    local_id = int(inserted[0]["ID"])
    next_line_id = fetchall(conn, "SELECT ISNULL(MAX(ID), 0) AS max_id FROM SORDER_LINE")[0]["max_id"]
    seen_products: set[str] = set()
    for index, line in enumerate(order.get("lines") or [], start=1):
        product_code = _text(line.get("product_code"))[:50]
        if not product_code or product_code in seen_products:
            continue
        seen_products.add(product_code)
        next_line_id = int(next_line_id) + 1
        line_code = line.get("sorder_line_code")
        if line_code is None:
            line_code = index * 10
        execute(
            conn,
            """
            INSERT INTO SORDER_LINE (
                ID, SORDER_LINE_CODE, SORDER_CODE, PRODUCT_CODE,
                QUANTITY, UNITPRICE, PROGRESSLEVEL, DISCOUNT, BL_QUANTITY
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, 0)
            """,
            (
                next_line_id,
                int(line_code),
                code,
                product_code,
                _num(line.get("quantity")),
                _num(line.get("unit_price")),
                _num(line.get("discount")),
            ),
        )
    return local_id


def _mark_pushed(conn, local_id: int, _code: str) -> None:
    """Record push time only.

    Keep PROGRESSLEVEL=0 (New Assabil) and do not overwrite SORDER_STATUS with the
    English backend label "processing" — Assabil owns the French status text, and
    mobile already maps backend processing to "en preparation".
    """
    execute(
        conn,
        """
        UPDATE SORDER
        SET LASTUPDATE = ?
        WHERE ID = ?
        """,
        (datetime.now(), local_id),
    )


def _local_id(conn, code: str) -> int | None:
    rows = fetchall(conn, "SELECT ID FROM SORDER WHERE SORDER_CODE = ?", (code,))
    if not rows:
        return None
    return int(rows[0]["ID"])


def _push_pending(client: BackendClient, orders: list[dict]) -> int:
    pushed = 0
    for order in orders:
        code = _text(order.get("sorder_code"))
        backend_id = order.get("id")
        if not code or backend_id is None:
            logger.warning("Skipping pending order without code or id: %s", order.get("id"))
            continue
        status = _text(order.get("sorder_status"))
        if status and status not in INBOUND_STATUSES:
            logger.info("Skipping %s with status %s", code, status)
            continue
        try:
            with connect() as conn:
                local_id = _local_id(conn, code)
                if local_id is None:
                    local_id = _insert_order(conn, order)
            client.push_order(int(backend_id))
            with connect() as conn:
                _mark_pushed(conn, local_id, code)
            pushed += 1
            logger.info("Pushed order %s (backend id %s), waiting Assabil (PROGRESSLEVEL=0)", code, backend_id)
        except Exception:
            logger.exception("Failed to import/push order %s", code)
    return pushed


def _load_lines(conn, code: str) -> list[dict]:
    rows = fetchall(
        conn,
        """
        SELECT SORDER_LINE_CODE, PRODUCT_CODE, BL_QUANTITY
        FROM SORDER_LINE
        WHERE SORDER_CODE = ?
        ORDER BY SORDER_LINE_CODE
        """,
        (code,),
    )
    for row in rows:
        row["PRODUCT_CODE"] = _text(row.get("PRODUCT_CODE"))
    return rows


def _push_local_updates(client: BackendClient, pending_codes: set[str]) -> int:
    """Push Assabil updates flagged PROGRESSLEVEL=20 (new Mymadec) to the backend.

    After a successful push, set PROGRESSLEVEL=30 (Sync Mymadec). Never write 40/50:
    Assabil UI only handles 0 / 10 / 20 / 30.
    """
    with connect() as conn:
        local_orders = fetchall(
            conn,
            """
            SELECT ID, SORDER_CODE, SORDER_STATUS, BL_AMOUNT, PROGRESSLEVEL
            FROM SORDER
            WHERE PROGRESSLEVEL = ?
            """,
            (PROGRESS_NEW_MYMADEC,),
        )
    sent = 0
    for order in local_orders:
        code = order["SORDER_CODE"]
        if code in pending_codes:
            continue
        backend_status = resolve_assabil_status(order.get("SORDER_STATUS"))
        if backend_status is None:
            logger.warning(
                "Order %s is PROGRESSLEVEL=20 but status %r is unknown — cannot sync",
                code,
                order.get("SORDER_STATUS"),
            )
            continue
        try:
            remote = client.order_by_code(code)
            backend_id = int(remote["id"])
            if _text(remote.get("sorder_status")) != backend_status:
                client.update_order_status(backend_id, backend_status)
            with connect() as conn:
                lines = _load_lines(conn, code)
            client.update_order_bl(backend_id, bl_payload(order, lines)["lines"], _num(order.get("BL_AMOUNT")))
            with connect() as conn:
                execute(
                    conn,
                    """
                    UPDATE SORDER
                    SET PROGRESSLEVEL = ?, LASTUPDATE = ?
                    WHERE ID = ?
                    """,
                    (PROGRESS_SYNC_MYMADEC, datetime.now(), int(order["ID"])),
                )
                execute(
                    conn,
                    "UPDATE SORDER_LINE SET PROGRESSLEVEL = ? WHERE SORDER_CODE = ?",
                    (PROGRESS_SYNC_MYMADEC, code),
                )
            sent += 1
            logger.info(
                "Sent status/BL for %s -> %s (PROGRESSLEVEL %s -> %s)",
                code,
                backend_status,
                PROGRESS_NEW_MYMADEC,
                PROGRESS_SYNC_MYMADEC,
            )
        except Exception:
            logger.exception("Failed to send status/BL for %s", code)
    return sent


def sync_orders() -> int:
    """Backend pending orders → SORDER → push, then local status/BL → backend.

    Mobile creates orders as pending; they enter the ETL queue immediately.
    No admin validate step. validated is only for legacy rows still in the API.
    """
    client = BackendClient()
    pending = client.pending_orders()
    logger.info("Pending orders from backend: %s", len(pending))
    pushed = _push_pending(client, pending)
    pending_codes = {_text(order.get("sorder_code")) for order in pending}
    updated = _push_local_updates(client, pending_codes)
    total = pushed + updated
    if total:
        logger.info("Orders sync done — pushed %s, status/BL %s", pushed, updated)
    else:
        logger.info("No order changes")
    return total
