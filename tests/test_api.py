from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import pytest

from app import seed
from app import operations as ops

RECEIPT = {"date": "2026-12-08", "product_name": "Товар В", "quantity": 4, "unit_cost": "250.50"}
SALE = {"date": "2026-12-09", "product_id": 2, "marketplace_id": 1, "quantity": 1, "unit_price": 400}


def product_names(client):
    return [p["name"] for p in client.get("/api/directories").json()["products"]]


def test_new_product_receipt_then_sale(client):
    assert client.post("/api/receipts", json=RECEIPT).status_code == 201
    product = next(p for p in client.get("/api/directories").json()["products"] if p["name"] == "Товар В")
    sale = {**SALE, "product_id": product["id"], "commission": "40.10"}
    assert client.post("/api/sales", json=sale).status_code == 201
    total = client.get("/api/operations", params={"product_id": product["id"]}).json()["total"]
    assert total["profit"] == 40000 - 25050 - 4010


def test_bad_input_and_shortage_return_readable_errors(client):
    r = client.post("/api/receipts", json={**RECEIPT, "quantity": 0, "unit_cost": -1})
    assert r.status_code == 422
    assert r.json()["detail"] == "Проверьте поля: Количество, Цена закупки"
    # Партия по 1000 ₽ уже продана: удалить поступление нельзя.
    r = client.delete("/api/receipts/2")
    assert r.status_code == 409
    assert "Не хватает остатка «Товар А»" in r.json()["detail"]
    assert len(client.get("/api/receipts").json()) == 3


@pytest.mark.parametrize("day", ["0001-01-01", "2099-01-01", (date.today() + timedelta(days=1)).isoformat()])
def test_impossible_date_is_rejected(client, day):
    r = client.post("/api/receipts", json={**RECEIPT, "date": day})
    assert r.status_code == 422 and "до сегодняшней" in r.json()["detail"]


@pytest.mark.parametrize("method, url", [
    ("DELETE", f"/api/sales/{'9' * 30}"), ("GET", f"/api/operations?product_id={'9' * 30}")])
def test_huge_id_is_not_a_server_error(client, method, url):
    assert client.request(method, url).status_code == 422


def test_empty_period(client):
    t = client.get("/api/summary?date_from=2027-01-01").json()["total"]
    assert t["revenue"] == 0 and t["margin"] is None


def test_delete_sale_and_return(client):
    r = client.post("/api/returns", json={"sale_id": 3, "date": "2026-12-10", "quantity": 1, "resellable": True})
    assert r.status_code == 201
    assert client.delete(f"/api/returns/{r.json()['id']}").status_code == 204
    assert client.get("/api/summary").json()["total"]["profit"] == 161000
    assert client.delete("/api/sales/3").status_code == 204
    assert client.get("/api/summary").json()["total"]["profit"] == 85000
    assert len(client.get("/api/receipts").json()) == 3


def test_product_name_ignores_case_and_spaces(client):
    client.post("/api/receipts", json={**RECEIPT, "product_name": "  товар   а "})
    assert product_names(client) == ["Товар А", "Товар Б"]


def test_mistyped_product_disappears_with_its_only_receipt(client):
    new_id = client.post("/api/receipts", json=RECEIPT).json()["id"]
    assert "Товар В" in product_names(client)
    client.delete(f"/api/receipts/{new_id}")
    assert product_names(client) == ["Товар А", "Товар Б"]


def test_simultaneous_sales_do_not_share_the_same_goods(client):
    with ThreadPoolExecutor(12) as pool:
        codes = list(pool.map(lambda _: client.post("/api/sales", json=SALE).status_code, range(12)))
    assert sorted(codes) == [201] * 3 + [409] * 9  # Товара Б осталось 3 шт.


def test_interrupted_first_run_does_not_leave_empty_database(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPIM_DB", str(tmp_path / "new.db"))
    with monkeypatch.context() as m:
        m.setattr(ops, "add_sale", lambda *a: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            seed.ensure()
    assert not (tmp_path / "new.db").exists()
    seed.ensure()
    assert (tmp_path / "new.db").exists()
