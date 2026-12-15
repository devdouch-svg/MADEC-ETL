"""Checks this ETL installation after an update. Read-only: nothing is synced or changed.

    python verify_update.py            # configuration, SQL Server, backend
    python verify_update.py --tests    # + the unit tests

Run it from the ETL folder, with the same Python and .env the service uses.
Exit code 0 = everything passed, 1 = something failed.
"""
from __future__ import annotations

import subprocess
import sys

results: list[tuple[bool, str]] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    results.append((ok, label))
    print(f"[{'OK  ' if ok else 'FAIL'}] {label}" + (f"  -> {detail}" if detail else ""))
    return ok


def main() -> int:
    check(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]} (3.10+ needed)")

    try:
        from config import settings
        import httpx
        import pyodbc
    except Exception as error:  # noqa: BLE001
        check(False, "dependencies import (pip install -r requirements.txt)", repr(error))
        return 1
    check(True, "dependencies import")

    check(bool(settings.SERVICE_TOKEN), "SERVICE_TOKEN is set in .env",
          "copy it from the admin 'Sync ETL' page")
    check(bool(settings.MSSQL_PASSWORD), "MSSQL_PASSWORD is set in .env")

    # Security rules (main.py refuses to start otherwise): https for a remote backend.
    check_url = getattr(settings, "check_backend_url", None)
    if check_url:
        try:
            check_url()
            check(True, "BACKEND_URL accepted (https, localhost, or ALLOW_INSECURE_HTTP=true)")
        except ValueError as error:
            check(False, "BACKEND_URL accepted", f"{error}")

    # SQL Server (intermediate database)
    try:
        from db.intermediate import REQUIRED_TABLES, connect, fetchall
        with connect() as conn:
            found = {r["name"] for r in fetchall(
                conn, "SELECT name FROM sys.tables WHERE name IN ('PRODUCT','USERS','SORDER','SORDER_LINE')")}
            check(True, f"SQL Server reachable ({settings.MSSQL_HOST}/{settings.MSSQL_DATABASE})")
            missing = [t for t in REQUIRED_TABLES if t not in found]
            check(not missing, "staging tables present", f"missing: {', '.join(missing)}")
            if "USERS" in found:
                columns = {r["name"] for r in fetchall(
                    conn, "SELECT name FROM sys.columns WHERE object_id = OBJECT_ID('USERS')")}
                check("USER_LOGIN" in columns, "USERS has the USER_LOGIN column")
            for table in ("PRODUCT", "USERS", "SORDER"):
                if table in found:
                    row = fetchall(conn, f"SELECT COUNT(*) AS n FROM {table} WHERE PROGRESSLEVEL = 0")[0]
                    print(f"       waiting for export in {table}: {row['n']}")
    except pyodbc.Error as error:
        detail = str(error)[:200]
        if "certificate" in str(error).lower():
            detail += "  | self-signed SQL Server certificate? set MSSQL_TRUST_SERVER_CERTIFICATE=true in .env"
        check(False, "SQL Server reachable", detail)
    except Exception as error:  # noqa: BLE001
        check(False, "SQL Server check", repr(error)[:200])

    # Backend
    base = settings.BACKEND_URL.rstrip("/")
    if not settings.SERVICE_TOKEN:
        check(False, f"backend accepts the token ({base}/sync/health)", "no SERVICE_TOKEN to try")
    else:
        try:
            response = httpx.get(f"{base}/sync/health", timeout=20,
                                 headers={"Authorization": f"Bearer {settings.SERVICE_TOKEN}"})
            check(response.status_code == 200, f"backend accepts the token ({base}/sync/health)",
                  f"HTTP {response.status_code}: {response.text[:120]}")
        except Exception as error:  # noqa: BLE001 - unreachable, bad URL...
            check(False, f"backend reachable ({base})", str(error)[:200])
    if base.startswith("http://") and not any(h in base for h in ("localhost", "127.0.0.1")):
        print("       warning: BACKEND_URL is plain HTTP to a remote host (the token travels in clear)")

    if "--tests" in sys.argv:
        tests = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"])
        check(tests.returncode == 0, "unit tests pass")

    failed = [label for ok, label in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    for label in failed:
        print(f"  FAILED: {label}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
