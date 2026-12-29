"""Settings, read from environment variables. A missing one stops the service at start."""

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings


class DbSettings(BaseSettings):
    db_host: str
    db_port: int = 5432
    db_name: str
    db_user: str
    db_password: SecretStr
    db_pool_size: int = Field(default=5, ge=1)


class OrdersSettings(DbSettings):
    catalog_url: str


class StorefrontSettings(BaseSettings):
    catalog_url: str
    orders_url: str


class TrafficSettings(BaseSettings):
    storefront_url: str
    interval_seconds: float = Field(default=1.0, gt=0)
