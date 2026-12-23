"""Контрольные цифры посчитаны вручную по таблицам из задания."""
import pytest

from app import operations as ops
from app import reports
from app.db import transaction

RUB = 100
NO_EXPENSES = {"commission": 0, "logistics": 0, "ads": 0}


def test_control_totals(con):
    t = reports.summary(con)["total"]
    assert t["revenue"] == 6900 * RUB
    assert t["cogs"] == 4000 * RUB
    assert t["expenses"] == 1290 * RUB
    assert t["profit"] == 1610 * RUB
    assert t["margin"] == pytest.approx(0.2333, abs=1e-4)


def test_profit_per_sale(con):
    rows = reports.operations(con)["operations"]
    assert [(r["cogs"] // RUB, r["profit"] // RUB) for r in rows] == [
        (1800, 650), (1000, 200), (1200, 760)]


def test_stock(con):
    s = reports.stock(con)
    assert s["value"] == 2800 * RUB
    assert {p["name"]: (p["quantity"], p["value"] // RUB) for p in s["products"]} == {
        "Товар А": (1, 1000), "Товар Б": (3, 1800)}


def test_period_filter_does_not_restart_fifo(con):
    """В отчёте только за 06.12 дешёвая партия по 800 уже списана пятого числа."""
    day = reports.summary(con, "2026-12-06", "2026-12-06")
    assert day["total"]["cogs"] == 1000 * RUB
    assert next(p for p in day["stock"]["products"] if p["name"] == "Товар А")["quantity"] == 1
    assert reports.stock(con, "2026-12-04")["value"] == 6800 * RUB  # до первой продажи


def test_previous_period_and_trend(con):
    s = reports.summary(con, "2026-12-06", "2026-12-07")
    assert (s["previous"]["date_from"], s["previous"]["date_to"]) == ("2026-12-04", "2026-12-05")
    assert s["previous"]["profit"] == 650 * RUB
    assert [(p["bucket"], p["profit"] // RUB) for p in s["trend"]["points"]] == [
        ("2026-12-06", 200), ("2026-12-07", 760)]
    assert reports.summary(con)["previous"] is None


def test_backdated_receipt_recalculates_later_sales_and_explains_why(con):
    with transaction(con):
        ops.add_receipt(con, 1, "2026-11-30", 1, 500 * RUB)
    # Ozon: 500 + 800, WB: 1000
    assert [r["cogs"] // RUB for r in reports.operations(con, product_id=1)["operations"]] == [1300, 1000]
    change = reports.changes(con)[0]
    assert change["profit_after"] - change["profit_before"] == 500 * RUB
    assert [(i["reason"], i["date"], i["fields"]) for i in change["items"]] == [
        ("fifo", "2026-12-05", [{"field": "cogs", "before": 1800 * RUB, "after": 1300 * RUB}])]


def test_good_return_restores_stock_and_keeps_sale_day(con):
    with transaction(con):
        ops.add_return(con, 3, "2026-12-10", 1, True, 120 * RUB, 60 * RUB)  # Товар Б, Ozon
    ret = reports.summary(con, "2026-12-10", "2026-12-10")["total"]
    # −1200 выручки, +600 себестоимости, +120 комиссии, −60 логистики
    assert (ret["revenue"], ret["cogs"], ret["profit"]) == (-1200 * RUB, -600 * RUB, -540 * RUB)
    assert ret["margin"] is None
    assert reports.summary(con, "2026-12-07", "2026-12-07")["total"]["profit"] == 760 * RUB
    assert reports.stock(con)["value"] == 3400 * RUB
    assert reports.stock(con, "2026-12-09")["value"] == 2800 * RUB  # до возврата


def test_defective_return_is_a_loss(con):
    with transaction(con):
        ops.add_return(con, 3, "2026-12-10", 1, False, 0, 0)
    assert reports.summary(con)["total"]["profit"] == (1610 - 1200) * RUB
    assert reports.stock(con)["value"] == 2800 * RUB


@pytest.mark.parametrize("args, message", [
    ((3, "2026-12-06", 1), "раньше продажи"), ((3, "2026-12-10", 3), "не больше 2"), ((99, "2026-12-10", 1), "не найдена")])
def test_impossible_return_is_rejected(con, args, message):
    with pytest.raises(ops.OperationError, match=message), transaction(con):
        ops.add_return(con, *args, True, 0, 0)


def test_goods_value_is_conserved(con):
    """Закупили = списали в себестоимость + осталось на складе."""
    with transaction(con):
        ops.add_receipt(con, 1, "2026-12-02", 7, 933_33)
        sale = ops.add_sale(con, 1, 2, "2026-12-04", 5, 1400 * RUB, NO_EXPENSES)
        ops.add_return(con, sale, "2026-12-08", 2, True, 0, 0)
    bought = sum(r["amount"] for r in reports.receipts(con))
    assert bought == reports.summary(con)["total"]["cogs"] + reports.stock(con)["value"]


def test_oversell_is_rejected_and_rolled_back(con):
    before = reports.summary(con)
    # На 04.12 есть 4 шт., но 3 из них нужны уже записанным более поздним продажам.
    with pytest.raises(ops.OperationError, match="06.12.2026"), transaction(con):
        ops.add_sale(con, 1, 1, "2026-12-04", 2, 1500 * RUB, NO_EXPENSES)
    assert reports.summary(con) == before
    assert reports.changes(con) == []


def test_details_match_summary(con):
    with transaction(con):
        ops.add_return(con, 1, "2026-12-08", 1, True, 100 * RUB, 0)
    s = reports.summary(con)
    keys = [k for k in s["total"] if k != "margin"]
    for row in s["products"]:
        detail = reports.operations(con, product_id=row["id"])["total"]
        assert all(detail[k] == row[k] for k in keys)
    for cell in s["cells"]:
        detail = reports.operations(con, product_id=cell["product_id"], marketplace_id=cell["marketplace_id"])["total"]
        assert all(detail[k] == cell[k] for k in keys)
    for part in (s["products"], s["marketplaces"], s["cells"]):
        assert all(sum(r[k] for r in part) == s["total"][k] for k in keys)
