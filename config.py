from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    MSSQL_HOST: str = "localhost"
    MSSQL_PORT: int = 1433
    MSSQL_DATABASE: str = "mymadec_intermediate"
    MSSQL_USER: str = "sa"
    MSSQL_PASSWORD: str = ""
    MSSQL_DRIVER: str = "ODBC Driver 18 for SQL Server"

    BACKEND_URL: str = "http://localhost:8000/api/v1"
    SERVICE_TOKEN: str = ""

    # Staging USERS has no role column. Backend requires a string.
    DEFAULT_USER_ROLE: str = "acheteur"

    # How often to pull pending rows (PROGRESSLEVEL=0). Default: every hour.
    SYNC_INTERVAL_MINUTES: int = 60
    RUN_ON_START: bool = True

    @property
    def odbc_connect_string(self) -> str:
        if self.MSSQL_DRIVER.strip() == "SQL Server":
            tls = "Encrypt=no;"
        else:
            tls = "TrustServerCertificate=yes;Encrypt=yes;"
        return (
            f"DRIVER={{{self.MSSQL_DRIVER}}};"
            f"SERVER={self.MSSQL_HOST},{self.MSSQL_PORT};"
            f"DATABASE={self.MSSQL_DATABASE};"
            f"UID={self.MSSQL_USER};PWD={self.MSSQL_PASSWORD};"
            f"{tls}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
