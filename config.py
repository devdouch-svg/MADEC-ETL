from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlsplit

from pydantic_settings import BaseSettings, SettingsConfigDict

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _odbc_value(value: str) -> str:
    """Brace-quote an ODBC value so `;` or `}` cannot add connection attributes."""
    return "{" + value.replace("}", "}}") + "}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    MSSQL_HOST: str = "localhost"
    MSSQL_PORT: int = 1433
    MSSQL_DATABASE: str = "mymadec_intermediate"
    MSSQL_USER: str = ""
    MSSQL_PASSWORD: str = ""
    MSSQL_DRIVER: str = "ODBC Driver 18 for SQL Server"
    # Only for a SQL Server with a self-signed certificate on a trusted network.
    MSSQL_TRUST_SERVER_CERTIFICATE: bool = False

    BACKEND_URL: str = "http://localhost:8000/api/v1"
    SERVICE_TOKEN: str = ""
    # Plain HTTP sends the service token in clear. Localhost is always allowed.
    ALLOW_INSECURE_HTTP: bool = False

    # Staging USERS has no role column. Backend requires a string.
    DEFAULT_USER_ROLE: str = "acheteur"

    # How often to pull pending rows (PROGRESSLEVEL=0). Default: every hour.
    SYNC_INTERVAL_MINUTES: int = 60
    RUN_ON_START: bool = True

    def check_backend_url(self) -> None:
        """Raise ValueError if the service token would travel over an unsafe URL."""
        parts = urlsplit(self.BACKEND_URL)
        if parts.scheme == "https" and parts.hostname:
            return
        if parts.scheme == "http" and parts.hostname:
            if parts.hostname in LOCAL_HOSTS or self.ALLOW_INSECURE_HTTP:
                return
        raise ValueError(
            "BACKEND_URL must use https:// (set ALLOW_INSECURE_HTTP=true only "
            "on a trusted private network)"
        )

    @property
    def odbc_connect_string(self) -> str:
        if self.MSSQL_DRIVER.strip() == "SQL Server":
            tls = "Encrypt=no;"
        else:
            trust = "yes" if self.MSSQL_TRUST_SERVER_CERTIFICATE else "no"
            tls = f"TrustServerCertificate={trust};Encrypt=yes;"
        return (
            f"DRIVER={{{self.MSSQL_DRIVER}}};"
            f"SERVER={self.MSSQL_HOST},{self.MSSQL_PORT};"
            f"DATABASE={self.MSSQL_DATABASE};"
            f"UID={_odbc_value(self.MSSQL_USER)};PWD={_odbc_value(self.MSSQL_PASSWORD)};"
            f"{tls}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
