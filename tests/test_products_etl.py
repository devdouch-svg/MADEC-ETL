"""
Offline verification of the products ETL (no real SQL / ODBC / backend required).

Run:
  source .venv/bin/activate
  pip install pytest respx
  pytest -q
"""
from __future__ import annotations

import sys
import types
from unittest.mock import MagicMock, patch

import httpx
import pytest

# ── stub pyodbc before any project import that needs it ──────────────────────
_fake_pyodbc = types.ModuleType("pyodbc")
_fake_pyodbc.connect = MagicMock()
_fake_pyodbc.Connection = object
sys.modules.setdefault("pyodbc", _fake_pyodbc)

from config import Settings  # noqa: E402
from sync.client import BackendClient, RETRY_DELAYS, _error_summary  # noqa: E402
from sync import products as products_mod  # noqa: E402
from sync.users import to_user_item  # noqa: E402
from db import intermediate as db_mod  # noqa: E402
from scheduler import run_products_sync  # noqa: E402


# ── config ───────────────────────────────────────────────────────────────────

def test_odbc_connect_string_driver18():
    s = Settings(
        MSSQL_HOST="db.local",
        MSSQL_PORT=1433,
        MSSQL_DATABASE="mid",
        MSSQL_USER="u",
        MSSQL_PASSWORD="p",
        MSSQL_DRIVER="ODBC Driver 18 for SQL Server",
        MSSQL_TRUST_SERVER_CERTIFICATE=False,
        SERVICE_TOKEN="tok",
    )
    cs = s.odbc_connect_string
    assert "DRIVER={ODBC Driver 18 for SQL Server}" in cs
    assert "SERVER=db.local,1433" in cs
    assert "DATABASE=mid" in cs
    assert "TrustServerCertificate=no" in cs
    assert "Encrypt=yes" in cs


def test_odbc_connect_string_legacy_sql_server():
    s = Settings(MSSQL_DRIVER="SQL Server", SERVICE_TOKEN="tok")
    assert "Encrypt=no" in s.odbc_connect_string
    assert "TrustServerCertificate" not in s.odbc_connect_string


# ── backend client ───────────────────────────────────────────────────────────

def _mock_http(handler):
    transport = httpx.MockTransport(handler)
    real_client = httpx.Client

    def client_factory(**kwargs):
        kwargs["transport"] = transport
        return real_client(**kwargs)

    return patch("sync.client.httpx.Client", side_effect=client_factory)


def test_health_ok():
    with patch("sync.client.settings") as settings:
        settings.BACKEND_URL = "http://localhost:8000/api/v1"
        settings.SERVICE_TOKEN = "secret-token"

        def handler(request: httpx.Request) -> httpx.Response:
            assert request.headers["Authorization"] == "Bearer secret-token"
            assert str(request.url).endswith("/sync/health")
            return httpx.Response(200, json={"status": "ok"})

        with _mock_http(handler), patch("sync.client.time.sleep"):
            assert BackendClient().health() == {"status": "ok"}


def test_sync_products_bulk_posts_items():
    with patch("sync.client.settings") as settings:
        settings.BACKEND_URL = "http://localhost:8000/api/v1/"
        settings.SERVICE_TOKEN = "tok"

        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = request.read()
            return httpx.Response(200, json={"upserted": 1})

        transport = httpx.MockTransport(handler)
        real_client = httpx.Client

        def client_factory(**kwargs):
            kwargs["transport"] = transport
            return real_client(**kwargs)

        with patch("sync.client.httpx.Client", side_effect=client_factory), patch("sync.client.time.sleep"):
            result = BackendClient().sync_products_bulk([{"product_code": "A", "name": "n"}])

        assert result == {"upserted": 1}
        assert captured["url"] == "http://localhost:8000/api/v1/sync/products/bulk"
        assert b'"product_code":"A"' in captured["body"] or b'"product_code": "A"' in captured["body"]


def test_client_retries_on_500_then_succeeds():
    with patch("sync.client.settings") as settings:
        settings.BACKEND_URL = "http://localhost:8000/api/v1"
        settings.SERVICE_TOKEN = "tok"

        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            if calls["n"] < 3:
                return httpx.Response(503, text="busy")
            return httpx.Response(200, json={"ok": True})

        transport = httpx.MockTransport(handler)
        real_client = httpx.Client

        def client_factory(**kwargs):
            kwargs["transport"] = transport
            return real_client(**kwargs)

        with patch("sync.client.httpx.Client", side_effect=client_factory), patch("sync.client.time.sleep") as sleep:
            assert BackendClient().health() == {"ok": True}
            assert calls["n"] == 3
            assert sleep.call_count == 2  # two retries before success


def test_client_does_not_retry_forever_on_500():
    with patch("sync.client.settings") as settings:
        settings.BACKEND_URL = "http://localhost:8000/api/v1"
        settings.SERVICE_TOKEN = "tok"

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="fail")

        with _mock_http(handler), patch("sync.client.time.sleep"):
            with pytest.raises(RuntimeError, match="Backend request failed"):
                BackendClient().health()


def test_client_fails_fast_on_401():
    with patch("sync.client.settings") as settings:
        settings.BACKEND_URL = "http://localhost:8000/api/v1"
        settings.SERVICE_TOKEN = "bad"

        calls = {"n": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(401, text="unauthorized")

        with _mock_http(handler), patch("sync.client.time.sleep") as sleep:
            with pytest.raises(httpx.HTTPStatusError):
                BackendClient().health()
            assert calls["n"] == 1
            sleep.assert_not_called()


# ── products sync mapping & drain ────────────────────────────────────────────

def _row(**kwargs):
    base = {
        "PRODUCT_CODE": "P1",
        "NAME": "Produit 1",
        "DESCRIPTION": "desc",
        "PRICE": 10.5,
        "DISCOUNT": 2,
        "HOLD": 0,
        "GAMME": "G",
        "FAMILLE": "F",
        "SOUSFAMILLE": "SF",
        "PRODUCTSALESGROUP_CODE": "SG",
    }
    base.update(kwargs)
    return base


def test_sync_products_empty():
    with patch.object(products_mod, "connect") as connect, patch.object(products_mod, "BackendClient") as BC:
        conn = MagicMock()
        connect.return_value.__enter__.return_value = conn
        with patch.object(products_mod, "fetchall", return_value=[]):
            assert products_mod.sync_products() == 0
        BC.return_value.sync_products_bulk.assert_not_called()


def test_sync_products_maps_fields_and_marks_progress():
    rows = [_row(HOLD=1, PRICE=None, DISCOUNT=None, DESCRIPTION=None)]
    bulk_payloads = []
    updates = []

    with patch.object(products_mod, "BackendClient") as BC:
        BC.return_value.sync_products_bulk.side_effect = lambda items: bulk_payloads.append(items) or {"ok": True}

        with patch.object(products_mod, "connect") as connect, \
             patch.object(products_mod, "fetchall", side_effect=[rows, []]), \
             patch.object(products_mod, "execute") as execute:
            connect.return_value.__enter__.return_value = MagicMock()
            # fetchall called once for select; second connect is for update only
            # Actually: loop: connect+fetchall (rows), bulk, connect+execute, len<BATCH break
            # So fetchall only once if we return rows then break on len < BATCH
            # Reset side_effect: only one fetchall in the loop when rows returned and len < 200
            fetch_calls = {"n": 0}

            def fetchall_side(conn, sql, params=()):
                fetch_calls["n"] += 1
                if fetch_calls["n"] == 1:
                    return rows
                return []

            with patch.object(products_mod, "fetchall", side_effect=fetchall_side):
                total = products_mod.sync_products()

            assert total == 1
            item = bulk_payloads[0][0]
            assert item["product_code"] == "P1"
            assert item["name"] == "Produit 1"
            assert item["description"] is None
            assert item["base_price"] is None
            assert item["discount_rate"] == 0.0
            assert item["is_active"] is False  # HOLD=1 inverted
            assert item["synced_from_intermediate"] is True
            assert item["unit"] is None
            assert item["society_code"] is None

            assert execute.called
            sql, params = execute.call_args[0][1], execute.call_args[0][2]
            assert "PROGRESSLEVEL = 10" in sql
            assert params == ("P1",)


def test_sync_products_drains_multiple_batches():
    batch1 = [_row(PRODUCT_CODE=f"A{i}") for i in range(products_mod.BATCH)]
    batch2 = [_row(PRODUCT_CODE="LAST")]
    calls = {"fetch": 0}

    def fetchall_side(conn, sql, params=()):
        calls["fetch"] += 1
        if calls["fetch"] == 1:
            return batch1
        if calls["fetch"] == 2:
            return batch2
        return []

    with patch.object(products_mod, "BackendClient") as BC, \
         patch.object(products_mod, "connect") as connect, \
         patch.object(products_mod, "fetchall", side_effect=fetchall_side), \
         patch.object(products_mod, "execute"):
        connect.return_value.__enter__.return_value = MagicMock()
        BC.return_value.sync_products_bulk.return_value = {}
        total = products_mod.sync_products()

    assert total == products_mod.BATCH + 1
    assert BC.return_value.sync_products_bulk.call_count == 2


def test_sync_products_does_not_update_progress_if_api_fails():
    rows = [_row()]
    with patch.object(products_mod, "BackendClient") as BC, \
         patch.object(products_mod, "connect") as connect, \
         patch.object(products_mod, "fetchall", return_value=rows), \
         patch.object(products_mod, "execute") as execute:
        connect.return_value.__enter__.return_value = MagicMock()
        BC.return_value.sync_products_bulk.side_effect = RuntimeError("backend down")
        with pytest.raises(RuntimeError, match="backend down"):
            products_mod.sync_products()
        execute.assert_not_called()


def test_bl_payload_uses_local_quantities():
    from sync.orders import bl_payload

    payload = bl_payload(
        {"BL_AMOUNT": 12.5},
        [{"SORDER_LINE_CODE": 10, "PRODUCT_CODE": "MR1", "BL_QUANTITY": 2}],
    )
    assert payload == {
        "bl_amount": 12.5,
        "lines": [{"product_code": "MR1", "bl_quantity": 2.0}],
    }


def test_mark_pushed_keeps_progress_zero_for_assabil():
    from sync import orders as orders_mod

    executed = []

    def fake_execute(conn, sql, params=()):
        executed.append((sql, params))

    with patch.object(orders_mod, "execute", side_effect=fake_execute):
        orders_mod._mark_pushed(object(), 18, "SMD_000005_FOOD")

    assert executed
    sql, params = executed[0]
    assert "LASTUPDATE" in sql
    assert "SORDER_STATUS" not in sql
    assert "PROGRESSLEVEL" not in sql
    assert params[1] == 18


def test_resolve_assabil_status_maps_french_labels():
    from sync.orders import resolve_assabil_status

    assert resolve_assabil_status("En cours de préparation") == "processing"
    assert resolve_assabil_status("Commande Annulé") == "cancelled"
    assert resolve_assabil_status("Commande Prête à récupérer") == "ready"
    assert resolve_assabil_status("Commande récupéré") == "delivered"
    assert resolve_assabil_status("Commande récupérée") == "delivered"
    assert resolve_assabil_status("Traitement en cours") == "processing"
    assert resolve_assabil_status("unknown") is None


def test_assabil_progress_handshake_values():
    from sync.orders import (
        PROGRESS_NEW_ASSABIL,
        PROGRESS_NEW_MYMADEC,
        PROGRESS_SYNC_ASSABIL,
        PROGRESS_SYNC_MYMADEC,
    )

    assert (PROGRESS_NEW_ASSABIL, PROGRESS_SYNC_ASSABIL, PROGRESS_NEW_MYMADEC, PROGRESS_SYNC_MYMADEC) == (
        0,
        10,
        20,
        30,
    )


def test_to_user_item_maps_staging_columns():
    item = to_user_item(
        {
            "USER_LOGIN": "elhoucine",
            "USER_NAME": "Hassan Alaoui",
            "MATRICULE": "A12345",
            "SOSCIETE": "MADEC",
            "AGENCE": "001",
            "HOLD": 0,
            "EMAIL": "hassan.alaoui@madec.ma",
        }
    )
    assert item == {
        "matricule": "A12345",
        "user_login": "elhoucine",
        "first_name": "Hassan",
        "last_name": "Alaoui",
        "email": "hassan.alaoui@madec.ma",
        "role": "acheteur",
        "societe": "MADEC",
        "agence": "001",
        "is_active": True,
        "synced_from_intermediate": True,
    }


def test_to_user_item_uses_login_as_email_and_matricule():
    item = to_user_item(
        {
            "USER_LOGIN": "hassan@madec.ma",
            "USER_NAME": "Hassan",
            "MATRICULE": None,
            "SOSCIETE": None,
            "AGENCE": None,
            "HOLD": 1,
            "EMAIL": None,
        }
    )
    assert item["matricule"] == "hassan@madec.ma"
    assert item["user_login"] == "hassan@madec.ma"
    assert item["email"] == "hassan@madec.ma"
    assert item["first_name"] == "Hassan"
    assert item["last_name"] == ""
    assert item["is_active"] is False


def test_to_user_item_prefers_email_column_over_login():
    item = to_user_item(
        {
            "USER_LOGIN": "MOHAMED.DIFFAA",
            "USER_NAME": "MOHAMED LARBI DIFFAA",
            "MATRICULE": "101884",
            "EMAIL": "mohamed.diffaa@madec.ma",
            "HOLD": 0,
        }
    )
    assert item["email"] == "mohamed.diffaa@madec.ma"
    assert item["matricule"] == "101884"
    assert item["user_login"] == "MOHAMED.DIFFAA"


def test_to_user_item_sends_user_login_not_matricule_as_login():
    """Client: USER_LOGIN is the unique login, not MATRICULE."""
    item = to_user_item(
        {
            "USER_LOGIN": "MOHAMED.DIFFAA",
            "USER_NAME": "MOHAMED LARBI DIFFAA",
            "MATRICULE": "101918",
            "HOLD": 0,
        }
    )
    assert item["user_login"] == "MOHAMED.DIFFAA"
    assert item["matricule"] == "101918"
    assert item["user_login"] != item["matricule"]


# ── ensure_schema ────────────────────────────────────────────────────────────

def test_ensure_schema_ok():
    with patch.object(db_mod, "connect") as connect, patch.object(
        db_mod,
        "fetchall",
        return_value=[
            {"name": "PRODUCT"},
            {"name": "USERS"},
            {"name": "SORDER"},
            {"name": "SORDER_LINE"},
        ],
    ):
        connect.return_value.__enter__.return_value = MagicMock()
        db_mod.ensure_schema()  # no raise


def test_ensure_schema_missing_table():
    with patch.object(db_mod, "connect") as connect, patch.object(db_mod, "fetchall", return_value=[]):
        connect.return_value.__enter__.return_value = MagicMock()
        with pytest.raises(RuntimeError, match="missing PRODUCT"):
            db_mod.ensure_schema()


# ── scheduler resilience ─────────────────────────────────────────────────────

def test_run_products_sync_swallows_errors():
    with patch.object(products_mod, "sync_products", side_effect=RuntimeError("boom")):
        run_products_sync()  # must not raise


# -- security ----------------------------------------------------------------

def test_odbc_password_cannot_inject_attributes():
    s = Settings(MSSQL_PASSWORD="a};Encrypt=no;x={", MSSQL_USER="u", SERVICE_TOKEN="tok")
    assert "PWD={a}};Encrypt=no;x={};" in s.odbc_connect_string


def test_trust_server_certificate_is_opt_in():
    s = Settings(MSSQL_TRUST_SERVER_CERTIFICATE=True, SERVICE_TOKEN="tok")
    assert "TrustServerCertificate=yes" in s.odbc_connect_string


@pytest.mark.parametrize(
    "url", ["https://api.example.com/api/v1", "http://localhost:8000/api/v1", "http://127.0.0.1/x"]
)
def test_backend_url_accepted(url):
    Settings(BACKEND_URL=url, ALLOW_INSECURE_HTTP=False).check_backend_url()


@pytest.mark.parametrize(
    "url", ["http://api.example.com", "http://localhost.evil.com", "http://localhost@evil.com", "ftp://x", ""]
)
def test_backend_url_rejected(url):
    with pytest.raises(ValueError):
        Settings(BACKEND_URL=url, ALLOW_INSECURE_HTTP=False).check_backend_url()


def test_error_summary_omits_echoed_input():
    resp = httpx.Response(
        422,
        json={"detail": [{"loc": ["body", "items", 0, "email"], "type": "value_error", "input": "secret@x.ma"}]},
    )
    summary = _error_summary(resp)
    assert "body.items.0.email: value_error" in summary
    assert "secret@x.ma" not in summary


def test_picked_up_status_survives_accent_damage():
    import unicodedata

    from sync.orders import resolve_assabil_status

    label = "Commande récupéré"
    for value in (
        label,
        unicodedata.normalize("NFD", label),
        "Commande r?cup?r?",
        label.encode("utf-8").decode("cp1252"),
        "Récupéré",
    ):
        assert resolve_assabil_status(value) == "delivered", repr(value)
    assert resolve_assabil_status("Commande en retard") is None
