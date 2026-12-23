"""DB_DRIVER chooses the database; without it everything stays on MySQL."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils import database  # noqa: E402


def _connection(monkeypatch, **settings):
    monkeypatch.setattr(database, "load_dotenv", lambda: None)
    monkeypatch.setattr(database.DatabaseConnection, "_instance", None)
    for name in ("DB_DRIVER", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_CHARSET"):
        monkeypatch.delenv(name, raising=False)
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    return database.DatabaseConnection()


@pytest.mark.parametrize("settings,expected", [
    ({}, "mysql+pymysql://magento:magento@localhost:3306/magento?charset=utf8mb4"),
    ({"DB_DRIVER": ""}, "mysql+pymysql://magento:magento@localhost:3306/magento?charset=utf8mb4"),
    ({"DB_DRIVER": "mysql", "DB_PORT": "3308"}, "mysql+pymysql://magento:magento@localhost:3308/magento?charset=utf8mb4"),
    ({"DB_DRIVER": "postgres"}, "postgresql+psycopg2://magento:magento@localhost:5432/magento"),
    ({"DB_DRIVER": "PostgreSQL", "DB_PORT": "5433"}, "postgresql+psycopg2://magento:magento@localhost:5433/magento"),
])
def test_connection_string(monkeypatch, settings, expected):
    assert _connection(monkeypatch, **settings).get_connection_string() == expected


def test_unknown_driver_is_rejected(monkeypatch):
    with pytest.raises(ValueError, match="DB_DRIVER"):
        _connection(monkeypatch, DB_DRIVER="oracle")
