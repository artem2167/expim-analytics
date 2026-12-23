import pytest
from fastapi.testclient import TestClient

from app import seed
from app.db import connect


@pytest.fixture
def con(tmp_path):
    """Чистая база с данными из задания."""
    c = connect(tmp_path / "test.db")
    seed.create(c)
    yield c
    c.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPIM_DB", str(tmp_path / "api.db"))
    from app.main import app
    with TestClient(app) as c:
        yield c
