import pytest
from pydantic import ValidationError

from shop.config import DbSettings, StorefrontSettings

DB = {"DB_HOST": "db", "DB_NAME": "shop", "DB_USER": "shop", "DB_PASSWORD": "s3cret"}


def test_missing_setting_is_named(monkeypatch):
    monkeypatch.setenv("CATALOG_URL", "http://catalog")
    monkeypatch.delenv("ORDERS_URL", raising=False)
    with pytest.raises(ValidationError, match="orders_url"):
        StorefrontSettings()


def test_password_is_not_shown(monkeypatch):
    for key, value in DB.items():
        monkeypatch.setenv(key, value)
    settings = DbSettings()
    assert "s3cret" not in repr(settings)
    assert settings.db_password.get_secret_value() == "s3cret"
