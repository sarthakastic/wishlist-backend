import pytest

from app.core import config


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+psycopg"])
def test_database_url_always_names_the_psycopg_driver(monkeypatch, scheme):
    monkeypatch.setenv("DATABASE_URL", f"{scheme}://u:p@host:5432/db")
    assert config._database_url() == "postgresql+psycopg://u:p@host:5432/db"


@pytest.mark.parametrize("value", [None, ""])
def test_missing_required_setting_stops_startup(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    else:
        monkeypatch.setenv("JWT_SECRET_KEY", value)
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        config._required("JWT_SECRET_KEY")
