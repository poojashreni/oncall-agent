"""Settings, read from environment variables. A missing one stops the service at start."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Without this, the error for a missing setting prints the other values, password included.
    model_config = SettingsConfigDict(hide_input_in_errors=True)


class DbSettings(Settings):
    db_host: str
    db_port: int = 5432
    db_name: str
    db_user: str
    db_password: SecretStr
    db_pool_size: int = Field(default=5, ge=1)


class OrdersSettings(DbSettings):
    catalog_url: str


class StorefrontSettings(Settings):
    catalog_url: str
    orders_url: str


class TrafficSettings(Settings):
    storefront_url: str
    interval_seconds: float = Field(default=1.0, gt=0)
