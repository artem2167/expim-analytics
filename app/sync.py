"""Загрузка с площадок: сырой ответ -> общий вид -> операции. Повторять безопасно."""
import json
from pathlib import Path

from . import operations as ops
from .marketplaces import Record, ozon, wb

ADAPTERS = {"ozon": ozon, "wb": wb}
MOCK_DIR = Path(__file__).parent / "marketplaces" / "mock"


def fetch(code: str, snapshot: str) -> dict:
    """В рабочей системе здесь запрос к API, в прототипе — сохранённый ответ."""
    return json.loads((MOCK_DIR / f"{code}_{snapshot}.json").read_text(encoding="utf-8"))


def _current(con, marketplace_id: int, rec: Record):
    """Что сейчас записано по этой операции: (id, поля) или (None, None)."""
    if rec.kind == "sale":
        row = con.execute("SELECT id, product_id, sale_date, quantity, unit_price FROM sales "
                          "WHERE marketplace_id = ? AND external_id = ?",
                          (marketplace_id, rec.external_id)).fetchone()
        if not row:
            return None, None
        expenses = dict(con.execute("SELECT type, amount FROM sale_expenses WHERE sale_id = ?", (row["id"],)).fetchall())
        return row["id"], (*tuple(row)[1:], expenses)
    row = con.execute(
        "SELECT t.id, t.return_date, t.quantity, t.refund, t.commission_refund, t.logistics, t.resellable "
        "FROM returns t JOIN sales s ON s.id = t.sale_id "
        "WHERE s.marketplace_id = ? AND s.external_id = ? AND t.external_id = ?",
        (marketplace_id, rec.sale_external_id, rec.external_id)).fetchone()
    return (row["id"], tuple(row)[1:]) if row else (None, None)


def _wanted(rec: Record, product_id: int):
    if rec.cancelled:
        return None
    if rec.kind == "sale":
        return product_id, rec.date, rec.quantity, rec.unit_price, rec.expenses
    return rec.date, rec.quantity, rec.refund, rec.commission_refund, rec.logistics, int(rec.resellable)


def _has_sale(con, marketplace_id: int, ret: Record, todo: list) -> bool:
    for rec, _ in todo:  # продажа из этой же загрузки: новая или только что отменённая
        if rec.external_id == ret.sale_external_id:
            return not rec.cancelled
    return con.execute("SELECT 1 FROM sales WHERE marketplace_id = ? AND external_id = ?",
                       (marketplace_id, ret.sale_external_id)).fetchone() is not None


def _apply(con, marketplace_id: int, rec: Record, product_id: int) -> None:
    row_id, _ = _current(con, marketplace_id, rec)
    if rec.kind == "sale":
        if rec.cancelled:
            con.execute("DELETE FROM sales WHERE id = ?", (row_id,))
            return
        sale_id = con.execute(
            """INSERT INTO sales (marketplace_id, external_id, product_id, sale_date, quantity, unit_price)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (marketplace_id, external_id) DO UPDATE SET product_id = excluded.product_id,
                   sale_date = excluded.sale_date, quantity = excluded.quantity, unit_price = excluded.unit_price
               RETURNING id""",
            (marketplace_id, rec.external_id, product_id, rec.date, rec.quantity, rec.unit_price)).fetchone()[0]
        ops.set_expenses(con, sale_id, rec.expenses)
        return
    con.execute(
        """INSERT INTO returns (sale_id, external_id, return_date, quantity, refund, commission_refund, logistics, resellable)
           SELECT id, ?, ?, ?, ?, ?, ?, ? FROM sales WHERE marketplace_id = ? AND external_id = ?
           ON CONFLICT (sale_id, external_id) DO UPDATE SET return_date = excluded.return_date,
               quantity = excluded.quantity, refund = excluded.refund, commission_refund = excluded.commission_refund,
               logistics = excluded.logistics, resellable = excluded.resellable""",
        (rec.external_id, *_wanted(rec, product_id), marketplace_id, rec.sale_external_id))


def _write(con, marketplace_id: int, records: list[Record], title: str) -> dict:
    """Записывает только отличия. Возвращает счётчики для протокола загрузки."""
    count = {"created": 0, "updated": 0, "unchanged": 0, "waiting": 0}
    todo, affected = [], set()
    products = dict(con.execute("SELECT external_sku, product_id FROM listings WHERE marketplace_id = ?",
                                (marketplace_id,)).fetchall())
    for rec in records:
        product_id = products[rec.sku]
        if product_id is None or (rec.kind == "return" and not _has_sale(con, marketplace_id, rec, todo)):
            count["waiting"] += 1
            continue
        row_id, now = _current(con, marketplace_id, rec)
        wanted = _wanted(rec, product_id)
        if now == wanted:
            count["unchanged"] += 1
            continue
        count["created" if row_id is None else "updated"] += 1
        todo.append((rec, product_id))
        affected.add(product_id)
        if rec.kind == "sale" and now:
            affected.add(now[0])  # товар мог смениться: пересчитать надо оба
    if todo:
        with ops.change(con, f"{title}: новых {count['created']}, изменённых {count['updated']}",
                        affected, strict=False):
            for rec, product_id in todo:
                _apply(con, marketplace_id, rec, product_id)
    return count


def run(con, code: str, snapshot: str) -> dict:
    """Одна загрузка. Вызывать внутри transaction()."""
    place = con.execute("SELECT id, name FROM marketplaces WHERE code = ?", (code,)).fetchone()
    adapter, response = ADAPTERS[code], fetch(code, snapshot)
    payloads = adapter.records(response)
    records = [adapter.parse(p) for p in payloads]

    con.executemany(
        "INSERT INTO listings (marketplace_id, external_sku, title) VALUES (?, ?, ?) "
        "ON CONFLICT (marketplace_id, external_sku) DO NOTHING",
        [(place["id"], r.sku, r.title) for r in records])
    count = _write(con, place["id"], records, f"Загрузка {place['name']}")
    result = {"received": len(records), **count, "control_total": adapter.control_total(response),
              "loaded_total": sum(r.quantity * r.unit_price for r in records if r.kind == "sale" and not r.cancelled)}
    run_id = con.execute(
        f"INSERT INTO sync_runs (marketplace_id, {', '.join(result)}) VALUES (?{', ?' * len(result)})",
        (place["id"], *result.values())).lastrowid

    for rec, payload in zip(records, payloads):
        text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        key = (place["id"], rec.external_id)
        old = con.execute("SELECT id, payload FROM raw_records WHERE marketplace_id = ? AND external_id = ? "
                          "AND is_current", key).fetchone()
        if old and old["payload"] == text:
            continue
        if old:
            con.execute("UPDATE raw_records SET is_current = 0 WHERE id = ?", (old["id"],))
        con.execute("INSERT INTO raw_records (sync_run_id, marketplace_id, external_id, external_sku, payload) "
                    "VALUES (?, ?, ?, ?, ?)", (run_id, *key, rec.sku, text))
    return result


def match_listing(con, listing_id: int, product_id: int) -> dict:
    """Сопоставляет артикул с товаром и проводит операции, которые его ждали."""
    row = con.execute("SELECT l.*, m.code FROM listings l JOIN marketplaces m ON m.id = l.marketplace_id "
                      "WHERE l.id = ?", (listing_id,)).fetchone()
    if not row:
        raise ops.NotFoundError("Артикул не найден")
    if row["product_id"] is not None:
        raise ops.OperationError("Этот артикул уже сопоставлен с товаром.")
    name = ops.product_name(con, product_id)
    con.execute("UPDATE listings SET product_id = ? WHERE id = ?", (product_id, listing_id))
    records = [ADAPTERS[row["code"]].parse(json.loads(r["payload"])) for r in con.execute(
        "SELECT payload FROM raw_records WHERE marketplace_id = ? AND external_sku = ? AND is_current ORDER BY id",
        (row["marketplace_id"], row["external_sku"]))]
    return _write(con, row["marketplace_id"], records, f"Артикул {row['external_sku']} сопоставлен с «{name}»")
