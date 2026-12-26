"""Test setup: every test gets its own empty database and data folder, and no scheduler.

SQLite by default. To run the same tests on PostgreSQL (as on the server), point
TEST_DATABASE_URL at an empty throwaway database; it is wiped before every test.
"""

import os
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

import app.config
from app.auth import hash_password

PASSWORD = "correct horse battery staple"
HX = {"HX-Request": "true"}
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")


def _empty_postgres(url: str) -> str:
    from sqlalchemy import create_engine, text

    import app.db

    if app.db._engine is not None:
        app.db._engine.dispose()
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    engine.dispose()
    return url


@pytest.fixture(autouse=True)
def default_clock():
    """Every test starts on the default calendar (Gregorian, New York time)."""
    from app import clock

    clock.set_mode(clock.DEFAULT)
    yield
    clock.set_mode(clock.DEFAULT)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    test_settings = replace(
        app.config.settings,
        password_hash=hash_password(PASSWORD),
        data_dir=tmp_path,
        database_url=(
            _empty_postgres(TEST_DATABASE_URL)
            if TEST_DATABASE_URL
            else f"sqlite:///{(tmp_path / 'test.sqlite3').as_posix()}"
        ),
        scheduler_enabled=False,
        vapid_private_key="",
        public_url="https://samori.tech",
    )
    monkeypatch.setattr(app.config, "settings", test_settings)
    return test_settings


@pytest.fixture
def client(settings):
    from app.main import app as fastapi_app

    with TestClient(fastapi_app, base_url="http://testserver") as c:
        yield c


@pytest.fixture
def auth(client):
    res = client.post("/app/login", data={"password": PASSWORD}, follow_redirects=False)
    assert res.status_code == 303
    return client


@pytest.fixture
def db(client):
    from app.db import SessionLocal

    with SessionLocal() as session:
        yield session
