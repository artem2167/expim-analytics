"""Изменение данных. Любая правка идёт внутри transaction() и change(): FIFO пересчитан,
а в журнале видно, какие показатели сдвинулись и из-за чего."""
import json
from collections.abc import Iterable
from contextlib import contextmanager
from datetime import date as Date

from . import fifo

FIELDS = ("quantity", "revenue", "cogs", "commission", "logistics", "ads")
TABLES = {"receipts": "поступление", "sales": "продажа", "returns": "возврат"}


class OperationError(Exception):
    """Понятная пользователю причина отказа."""


class NotFoundError(OperationError):
    pass


def ru_date(iso: str) -> str:
    return Date.fromisoformat(iso).strftime("%d.%m.%Y")


# ---------- Пересчёт и журнал ----------

def rebuild_fifo(con, product_id: int) -> None:
    """Пересчитывает товар целиком, поэтому запись задним числом сама меняет
    себестоимость всех последующих продаж."""
    args = (product_id,)
    result = fifo.allocate(
        [fifo.Lot(*r) for r in con.execute(
            "SELECT id, receipt_date, quantity FROM receipts WHERE product_id = ?", args)],
        [fifo.Sale(*r) for r in con.execute(
            "SELECT id, sale_date, quantity FROM sales WHERE product_id = ?", args)],
        [fifo.Return(*r) for r in con.execute(
            "SELECT t.id, t.return_date, t.quantity, t.sale_id, t.resellable FROM returns t "
            "JOIN sales s ON s.id = t.sale_id WHERE s.product_id = ?", args)])
    # Чистим и по партии, и по продаже: после смены товара у продажи старые строки не остаются.
    con.execute("DELETE FROM fifo_allocations WHERE sale_id IN (SELECT id FROM sales WHERE product_id = ?1) "
                "OR receipt_id IN (SELECT id FROM receipts WHERE product_id = ?1)", args)
    con.execute("DELETE FROM return_allocations WHERE receipt_id IN (SELECT id FROM receipts WHERE product_id = ?1) "
                "OR return_id IN (SELECT t.id FROM returns t JOIN sales s ON s.id = t.sale_id WHERE s.product_id = ?1)", args)
    con.executemany("INSERT INTO fifo_allocations (sale_id, receipt_id, quantity) VALUES (?, ?, ?)",
                    [(*key, n) for key, n in result.sold.items()])
    con.executemany("INSERT INTO return_allocations (return_id, receipt_id, quantity) VALUES (?, ?, ?)",
                    [(*key, n) for key, n in result.returned.items()])


def _snapshot(con, product_ids: list[int]) -> tuple[dict, int]:
    marks = ",".join("?" * len(product_ids))
    rows = {(r["kind"], r["id"]): dict(r) for r in con.execute(
        f"SELECT * FROM v_operation_economics WHERE product_id IN ({marks})", product_ids)}
    stock = con.execute(
        f"""SELECT COALESCE(SUM(unit_cost * (quantity
                - COALESCE((SELECT SUM(quantity) FROM fifo_allocations WHERE receipt_id = r.id), 0)
                + COALESCE((SELECT SUM(quantity) FROM return_allocations WHERE receipt_id = r.id), 0))), 0)
            FROM receipts r WHERE product_id IN ({marks})""", product_ids).fetchone()[0]
    return rows, stock


def _profit(row: dict | None) -> int:
    return row["revenue"] - row["cogs"] - row["commission"] - row["logistics"] - row["ads"] if row else 0


def _diff(before: dict, after: dict) -> list[dict]:
    items = []
    for key in before.keys() | after.keys():
        old, new = before.get(key), after.get(key)
        fields = [{"field": f, "before": old[f] if old else None, "after": new[f] if new else None}
                  for f in FIELDS if not (old and new and old[f] == new[f])]
        if not fields:
            continue
        row = new or old
        if old and new:
            reason = "fifo" if [f["field"] for f in fields] == ["cogs"] else "edited"
        else:
            reason = "added" if new else "removed"
        items.append({
            "kind": row["kind"], "date": row["op_date"], "product": row["product"],
            "marketplace": row["marketplace"], "quantity": abs(row["quantity"]), "reason": reason,
            "profit_before": _profit(old), "profit_after": _profit(new),
            "fields": fields if old and new else []})
    return sorted(items, key=lambda i: (i["reason"] == "fifo", i["date"], i["product"], i["marketplace"]))


@contextmanager
def change(con, title: str, product_ids: Iterable[int], strict: bool = True):
    """Сравнивает показатели товаров до и после правки и записывает разницу в журнал.

    strict: ручная правка не должна оставить продажу без товара. Данные площадки (strict=False)
    принимаются всегда: продажа уже произошла, и терять её нельзя.
    """
    ids = sorted(set(product_ids))
    before, stock_before = _snapshot(con, ids)
    yield
    for product_id in ids:
        rebuild_fifo(con, product_id)
    after, stock_after = _snapshot(con, ids)

    if strict:
        for key, row in sorted(after.items(), key=lambda kv: (kv[1]["op_date"], kv[0])):
            if row["uncovered"] > before.get(key, {"uncovered": 0})["uncovered"]:
                raise OperationError(
                    f"Не хватает остатка «{row['product']}» для продажи {ru_date(row['op_date'])}: "
                    f"нужно {row['quantity']} шт., доступно {row['quantity'] - row['uncovered']} шт. "
                    "Проверьте дату и количество или сначала добавьте поступление.")

    items = _diff(before, after)
    if items or stock_before != stock_after:
        con.execute(
            "INSERT INTO changes (title, profit_before, profit_after, stock_before, stock_after, items) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, sum(map(_profit, before.values())), sum(map(_profit, after.values())),
             stock_before, stock_after, json.dumps(items, ensure_ascii=False)))


# ---------- Справочники ----------

def get_or_create_product(con, name: str) -> int:
    name = " ".join(name.split())
    # Сравниваем в Python: регистр кириллицы SQLite не различает корректно.
    for row in con.execute("SELECT id, name FROM products"):
        if row["name"].casefold() == name.casefold():
            return row["id"]
    return con.execute("INSERT INTO products (name) VALUES (?)", (name,)).lastrowid


def _name(con, table: str, row_id: int, message: str) -> str:
    row = con.execute(f"SELECT name FROM {table} WHERE id = ?", (row_id,)).fetchone()
    if not row:
        raise NotFoundError(message)
    return row["name"]


def product_name(con, product_id: int) -> str:
    return _name(con, "products", product_id, "Товар не найден")


# ---------- Ручные операции ----------

def add_receipt(con, product_id: int, date: str, quantity: int, unit_cost: int) -> int:
    title = f"Добавлено поступление {ru_date(date)}, {product_name(con, product_id)}, {quantity} шт."
    with change(con, title, [product_id]):
        return con.execute(
            "INSERT INTO receipts (product_id, receipt_date, quantity, unit_cost) VALUES (?, ?, ?, ?)",
            (product_id, date, quantity, unit_cost)).lastrowid


def add_sale(con, product_id: int, marketplace_id: int, date: str, quantity: int, unit_price: int,
             expenses: dict[str, int], external_id: str | None = None) -> int:
    place = _name(con, "marketplaces", marketplace_id, "Площадка не найдена")
    title = f"Добавлена продажа {ru_date(date)}, {place}, {product_name(con, product_id)}, {quantity} шт."
    with change(con, title, [product_id]):
        sale_id = con.execute(
            "INSERT INTO sales (product_id, marketplace_id, external_id, sale_date, quantity, unit_price) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (product_id, marketplace_id, external_id, date, quantity, unit_price)).lastrowid
        set_expenses(con, sale_id, expenses)
        return sale_id


def set_expenses(con, sale_id: int, expenses: dict[str, int]) -> None:
    con.execute("DELETE FROM sale_expenses WHERE sale_id = ?", (sale_id,))
    con.executemany("INSERT INTO sale_expenses (sale_id, type, amount) VALUES (?, ?, ?)",
                    [(sale_id, kind, amount) for kind, amount in expenses.items()])


def add_return(con, sale_id: int, date: str, quantity: int, resellable: bool,
               commission_refund: int, logistics: int) -> int:
    sale = con.execute(
        "SELECT s.*, p.name AS product, "
        "s.quantity - COALESCE((SELECT SUM(quantity) FROM returns WHERE sale_id = s.id), 0) AS returnable "
        "FROM sales s JOIN products p ON p.id = s.product_id WHERE s.id = ?", (sale_id,)).fetchone()
    if not sale:
        raise NotFoundError("Продажа не найдена, возможно, её уже удалили")
    if date < sale["sale_date"]:
        raise OperationError(f"Возврат не может быть раньше продажи ({ru_date(sale['sale_date'])}).")
    if quantity > sale["returnable"]:
        raise OperationError(f"По этой продаже можно вернуть не больше {sale['returnable']} шт.")
    title = f"Добавлен возврат {ru_date(date)}, {sale['product']}, {quantity} шт."
    with change(con, title, [sale["product_id"]]):
        return con.execute(
            "INSERT INTO returns (sale_id, return_date, quantity, refund, commission_refund, logistics, resellable) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sale_id, date, quantity, quantity * sale["unit_price"], commission_refund, logistics,
             int(resellable))).lastrowid


def delete_operation(con, table: str, row_id: int) -> None:
    source = {"receipts": "SELECT product_id, receipt_date AS d, quantity FROM receipts WHERE id = ?",
              "sales": "SELECT product_id, sale_date AS d, quantity FROM sales WHERE id = ?",
              "returns": "SELECT s.product_id, t.return_date AS d, t.quantity FROM returns t "
                         "JOIN sales s ON s.id = t.sale_id WHERE t.id = ?"}[table]
    row = con.execute(source, (row_id,)).fetchone()
    if not row:
        raise NotFoundError("Операция не найдена, возможно, её уже удалили")
    product_id = row["product_id"]
    title = f"Удалено: {TABLES[table]} {ru_date(row['d'])}, {product_name(con, product_id)}, {row['quantity']} шт."
    with change(con, title, [product_id]):
        con.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))
    # Товар без операций и артикулов — обычно опечатка: не оставляем его в списках.
    con.execute(
        """DELETE FROM products WHERE id = ?1
           AND NOT EXISTS (SELECT 1 FROM receipts WHERE product_id = ?1)
           AND NOT EXISTS (SELECT 1 FROM sales    WHERE product_id = ?1)
           AND NOT EXISTS (SELECT 1 FROM listings WHERE product_id = ?1)""", (product_id,))
