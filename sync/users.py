from __future__ import annotations

import logging

from config import settings
from db.intermediate import connect, execute, fetchall
from sync.client import BackendClient

logger = logging.getLogger("etl.users")

BATCH = 200


def _split_name(user_name: str | None) -> tuple[str, str]:
    text = (user_name or "").strip()
    if not text:
        return "", ""
    parts = text.split(None, 1)
    if len(parts) == 1:
        return parts[0], ""
    return parts[0], parts[1]


def _resolve_email(row: dict, login: str) -> str | None:
    """Prefer USERS.EMAIL; fall back to USER_LOGIN when it looks like an address."""
    email = (row.get("EMAIL") or "").strip()
    if email:
        return email
    if "@" in login:
        return login
    return None


def to_user_item(row: dict) -> dict:
    """Map intermediate USERS columns onto the backend bulk payload.

    USER_LOGIN is the unique login (client requirement) and is sent as
    user_login. MATRICULE stays the HR code when present; otherwise falls
    back to USER_LOGIN. EMAIL is preferred when present; otherwise
    USER_LOGIN is used only if it looks like an address.
    """
    login = (row.get("USER_LOGIN") or "").strip()
    matricule = (row.get("MATRICULE") or "").strip() or login
    first_name, last_name = _split_name(row.get("USER_NAME"))
    agence = row.get("AGENCE")
    return {
        "matricule": matricule,
        "user_login": login or None,
        "first_name": first_name,
        "last_name": last_name,
        "email": _resolve_email(row, login),
        "role": settings.DEFAULT_USER_ROLE,
        "societe": row.get("SOSCIETE"),
        "agence": None if agence is None else str(agence),
        "is_active": not bool(row.get("HOLD")),
        "synced_from_intermediate": True,
    }


def sync_users() -> int:
    """USERS (PROGRESSLEVEL=0) → backend → PROGRESSLEVEL=10."""
    client = BackendClient()
    total = 0

    while True:
        with connect() as conn:
            rows = fetchall(
                conn,
                """
                SELECT TOP (?) ID, USER_LOGIN, USER_NAME, MATRICULE, SOSCIETE, AGENCE, HOLD, EMAIL
                FROM USERS
                WHERE PROGRESSLEVEL = 0
                ORDER BY ID
                """,
                (BATCH,),
            )
            if not rows:
                break

            items = [to_user_item(r) for r in rows]

        client.sync_users_bulk(items)

        ids = tuple(r["ID"] for r in rows)
        placeholders = ",".join("?" * len(ids))
        with connect() as conn:
            execute(
                conn,
                f"UPDATE USERS SET PROGRESSLEVEL = 10 WHERE ID IN ({placeholders})",
                ids,
            )

        total += len(items)
        logger.info("Synced batch of %s users (total %s)", len(items), total)

        if len(items) < BATCH:
            break

    if total:
        logger.info("Synced %s users to backend", total)
    else:
        logger.info("No pending users (PROGRESSLEVEL=0)")
    return total
