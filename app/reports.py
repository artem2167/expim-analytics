"""Чтение данных. Суммы считает SQL, здесь только свёртка по разрезам."""
import json
from datetime import date, timedelta

from .db import read_sql

EXPENSES = ("commission", "logistics", "ads")
SUMMED = ("operations", "quantity", "revenue", "cogs", *EXPENSES, "profit", "uncovered")
DAYS_ON_CHART = 62  # длиннее — показываем по месяцам


def _total(rows, **head) -> dict:
    out = dict(head)
    for key in SUMMED:
        out[key] = sum(r[key] for r in rows)
    out["expenses"] = sum(out[k] for k in EXPENSES)
    # Без положительной выручки маржинальность не определена: None, а не 0 %.
    out["margin"] = out["profit"] / out["revenue"] if out["revenue"] > 0 else None
    return out


def _group(rows, id_key: str, name_key: str) -> list[dict]:
    groups: dict[int, list] = {}
    for r in rows:
        groups.setdefault(r[id_key], []).append(r)
    result = [_total(g, id=key, name=g[0][name_key]) for key, g in groups.items()]
    return sorted(result, key=lambda x: -x["profit"])


def _pnl(con, date_from, date_to) -> list:
    return con.execute(read_sql("report_pnl.sql"), {"date_from": date_from, "date_to": date_to}).fetchall()


def summary(con, date_from=None, date_to=None) -> dict:
    rows = _pnl(con, date_from, date_to)
    first, last = con.execute(
        "SELECT MIN(d), MAX(d) FROM (SELECT MIN(sale_date) d FROM sales UNION ALL SELECT MAX(sale_date) FROM sales "
        "UNION ALL SELECT MAX(return_date) FROM returns)").fetchone()
    return {
        "total": _total(rows),
        "products": _group(rows, "product_id", "product"),
        "marketplaces": _group(rows, "marketplace_id", "marketplace"),
        "cells": [_total([r], product_id=r["product_id"], marketplace_id=r["marketplace_id"]) for r in rows],
        "previous": _previous(con, date_from, date_to),
        "trend": _trend(con, date_from or first, date_to or last) if rows else None,
        "stock": stock(con, date_to),
        "last_date": last,
    }


def _previous(con, date_from, date_to) -> dict | None:
    """Такой же по длине период прямо перед выбранным. None, если сравнивать не с чем."""
    if not (date_from and date_to and date_from <= date_to):
        return None
    start, end = date.fromisoformat(date_from), date.fromisoformat(date_to)
    before_end = start - timedelta(days=1)
    before_start = before_end - (end - start)
    total = _total(_pnl(con, before_start.isoformat(), before_end.isoformat()))
    if not total["operations"]:
        return None
    return {"date_from": before_start.isoformat(), "date_to": before_end.isoformat(), **total}


def _trend(con, date_from: str, date_to: str) -> dict:
    by_day = (date.fromisoformat(date_to) - date.fromisoformat(date_from)).days < DAYS_ON_CHART
    return {"by": "day" if by_day else "month", "date_from": date_from, "date_to": date_to,
            "points": [dict(r) for r in con.execute(read_sql("report_trend.sql"), {
                "date_from": date_from, "date_to": date_to, "length": 10 if by_day else 7})]}


def stock(con, date_to=None) -> dict:
    products: dict[int, dict] = {}
    for r in con.execute(read_sql("report_stock.sql"), {"date_to": date_to}):
        p = products.setdefault(r["product_id"], {
            "id": r["product_id"], "name": r["product"], "quantity": 0, "value": 0, "lots": []})
        value = r["remaining"] * r["unit_cost"]
        p["quantity"] += r["remaining"]
        p["value"] += value
        p["lots"].append({"id": r["id"], "date": r["receipt_date"], "quantity": r["quantity"],
                          "remaining": r["remaining"], "unit_cost": r["unit_cost"], "value": value})
    items = sorted(products.values(), key=lambda p: -p["value"])
    return {"quantity": sum(p["quantity"] for p in items),
            "value": sum(p["value"] for p in items), "products": items}


def operations(con, date_from=None, date_to=None, product_id=None, marketplace_id=None) -> dict:
    """Продажи и возвраты, из которых сложился показатель, с партиями каждой операции."""
    params = {"date_from": date_from, "date_to": date_to,
              "product_id": product_id, "marketplace_id": marketplace_id}
    where = """
        (:date_from IS NULL OR op_date >= :date_from)
        AND (:date_to IS NULL OR op_date <= :date_to)
        AND (:product_id IS NULL OR product_id = :product_id)
        AND (:marketplace_id IS NULL OR marketplace_id = :marketplace_id)"""
    rows = [dict(r) for r in con.execute(
        f"""SELECT *, 1 AS operations, revenue - cogs - commission - logistics - ads AS profit
            FROM v_operation_economics WHERE {where} ORDER BY op_date, kind DESC, id""", params)]
    lots: dict[tuple, list] = {}
    for kind, table, key in (("sale", "fifo_allocations", "sale_id"), ("return", "return_allocations", "return_id")):
        for a in con.execute(
            f"""SELECT a.{key} AS id, a.quantity, r.receipt_date, r.unit_cost
                FROM {table} a JOIN receipts r ON r.id = a.receipt_id
                WHERE a.{key} IN (SELECT id FROM v_operation_economics WHERE kind = '{kind}' AND {where})
                ORDER BY r.receipt_date, r.id""", params):
            lots.setdefault((kind, a["id"]), []).append(
                {"date": a["receipt_date"], "quantity": a["quantity"], "unit_cost": a["unit_cost"]})
    returned = dict(con.execute("SELECT sale_id, SUM(quantity) FROM returns GROUP BY sale_id").fetchall())
    for r in rows:
        r["expenses"] = sum(r[k] for k in EXPENSES)
        r["margin"] = r["profit"] / r["revenue"] if r["revenue"] > 0 else None
        r["lots"] = lots.get((r["kind"], r["id"]), [])
        r["returnable"] = r["quantity"] - returned.get(r["id"], 0) if r["kind"] == "sale" else 0
    return {"total": _total(rows), "operations": rows}


def receipts(con, date_from=None, date_to=None) -> list[dict]:
    return [dict(r) for r in con.execute(
        """SELECT r.id, r.receipt_date, p.name AS product, r.quantity, r.unit_cost,
                  r.quantity * r.unit_cost AS amount
           FROM receipts r JOIN products p ON p.id = r.product_id
           WHERE (:date_from IS NULL OR r.receipt_date >= :date_from)
             AND (:date_to IS NULL OR r.receipt_date <= :date_to)
           ORDER BY r.receipt_date, r.id""", {"date_from": date_from, "date_to": date_to})]


def directories(con) -> dict:
    return {t: [dict(r) for r in con.execute(f"SELECT id, name FROM {t} ORDER BY name")]
            for t in ("products", "marketplaces")}


def changes(con, limit: int = 50) -> list[dict]:
    return [{**dict(r), "items": json.loads(r["items"])}
            for r in con.execute("SELECT * FROM changes ORDER BY id DESC LIMIT ?", (limit,))]


def sync_status(con) -> dict:
    return {
        "runs": [dict(r) for r in con.execute(
            "SELECT r.*, m.name AS marketplace FROM sync_runs r JOIN marketplaces m ON m.id = r.marketplace_id "
            "ORDER BY r.id DESC LIMIT 20")],
        "unmatched": [dict(r) for r in con.execute(
            """SELECT l.id, l.external_sku, l.title, m.name AS marketplace,
                      (SELECT COUNT(*) FROM raw_records w WHERE w.marketplace_id = l.marketplace_id
                       AND w.external_sku = l.external_sku AND w.is_current) AS waiting
               FROM listings l JOIN marketplaces m ON m.id = l.marketplace_id
               WHERE l.product_id IS NULL ORDER BY l.id""")],
    }
