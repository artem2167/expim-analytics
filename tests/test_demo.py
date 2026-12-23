"""Публичный показ: посетители изолированы, чужое имя файла не проходит, место ограничено."""
import pytest
from fastapi.testclient import TestClient

from app import demo

SALE = dict(date="2026-12-08", product_id=2, marketplace_id=1, quantity=1, unit_price=1000)


@pytest.fixture
def visitors(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPIM_DB", str(tmp_path / "source.db"))
    monkeypatch.setenv("EXPIM_DEMO", "1")
    from app.main import app
    with TestClient(app) as first:
        second = TestClient(app)
        assert "demo" in first.get("/").cookies and "demo" in second.get("/").cookies
        yield first, second


def profit(client):
    return client.get("/api/summary").json()["total"]["profit"]


def test_visitors_do_not_see_each_other(visitors):
    first, second = visitors
    assert first.post("/api/sales", json=SALE).status_code == 201
    assert profit(first) == 2010_00
    assert profit(second) == 1610_00


def test_reset_restores_only_own_copy(visitors):
    first, second = visitors
    for client in visitors:
        client.post("/api/sales", json=SALE)
    assert first.post("/api/demo/reset").status_code == 204
    assert (profit(first), profit(second)) == (1610_00, 2010_00)
    assert first.post("/api/sales", json=SALE).status_code == 201


@pytest.mark.parametrize("cookie", ["", "../source", "A" * 32, "0" * 31, "0" * 32 + "/x"])
def test_foreign_cookie_is_rejected(visitors, cookie):
    client = visitors[0]
    client.cookies.clear()
    assert client.get("/api/summary", headers={"cookie": f"demo={cookie}"}).status_code == 403


def test_oldest_copy_is_evicted(visitors, monkeypatch, tmp_path):
    monkeypatch.setattr(demo, "MAX_COPIES", 2)
    for n in range(4):
        demo.open_copy(f"{n:032x}").close()
    assert len(list((tmp_path / "visitors").glob("*.db"))) == 2


def test_full_copy_explains_itself_and_can_be_reset(visitors, monkeypatch):
    client = visitors[0]
    profit(client)
    monkeypatch.setattr(demo, "MAX_PAGES", 1)  # меньше уже занятого: расти некуда
    answers = [client.post("/api/receipts", json=dict(
        date="2026-12-08", product_name=f"{n:0120}", quantity=1, unit_cost=1)) for n in range(120)]
    assert {r.status_code for r in answers} == {201, 409}
    assert "Верните исходные" in answers[-1].json()["detail"]
    assert client.post("/api/demo/reset").status_code == 204
    assert profit(client) == 1610_00


def test_usual_mode_has_no_demo(client):
    page = client.get("/")
    assert 'class="demo"' not in page.text and "demo" not in page.cookies
    assert client.post("/api/demo/reset").status_code == 404
