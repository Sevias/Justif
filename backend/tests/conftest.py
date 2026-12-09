"""Tests run against a real PostgreSQL (database `justif_test`).

Locally: `docker compose up -d db storage` from the repo root. In CI, a service container.
"""

import os
from collections.abc import Iterator

import psycopg
import pytest

BASE_URL = os.environ.get(
    "JUSTIF_TEST_DATABASE_URL", "postgresql+psycopg://justif:justif@localhost:5432/justif_test"
)
os.environ["JUSTIF_DATABASE_URL"] = BASE_URL
os.environ.setdefault("JUSTIF_NEW_PASSWORD", "un-mot-de-passe-solide")

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from justif_api.db import get_engine  # noqa: E402
from justif_api.main import app  # noqa: E402

PASSWORD = "un-mot-de-passe-solide"


def _ensure_database() -> None:
    admin_url, dbname = BASE_URL.replace("+psycopg", "").rsplit("/", 1)
    with psycopg.connect(f"{admin_url}/postgres", autocommit=True) as conn:
        exists = conn.execute("select 1 from pg_database where datname = %s", (dbname,)).fetchone()
        if not exists:
            conn.execute(f'create database "{dbname}"')


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    _ensure_database()
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
def clean_tables() -> Iterator[None]:
    yield
    with get_engine().begin() as conn:
        conn.execute(
            text(
                "truncate document, user_session, membership, user_account, organization,"
                " mail_message, account, statement, payment_card, procrastinate_jobs cascade"
            )
        )


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def owner() -> str:
    from justif_api.cli import create_user

    create_user("Owner@Example.com", "Lalulu Test", "LU")
    return "owner@example.com"
