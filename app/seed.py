"""Тестовые данные из задания. Год в задании не указан, принят 2026."""
import os

from . import operations as ops
from .db import connect, db_path, read_sql, transaction

SCHEMA_VERSION = 2

RECEIPTS = [
    ("2026-12-01", "Товар А", 1, 800_00),
    ("2026-12-03", "Товар А", 3, 1000_00),
    ("2026-12-04", "Товар Б", 5, 600_00),
]
# Последнее поле — номер операции на площадке: по нему загрузка узнаёт уже известные продажи.
SALES = [
    ("2026-12-05", "ozon", "Товар А", 2, 1500_00, (300_00, 100_00, 150_00), "OZ-1001/501"),
    ("2026-12-06", "wb", "Товар А", 1, 1500_00, (150_00, 50_00, 100_00), "wb-7001"),
    ("2026-12-07", "ozon", "Товар Б", 2, 1200_00, (240_00, 120_00, 80_00), "OZ-1003/502"),
]
LISTINGS = [("ozon", "501", "Товар А"), ("ozon", "502", "Товар Б"), ("wb", "88001", "Товар А"), ("wb", "88002", "Товар Б")]


class OutdatedDatabase(Exception):
    pass


def create(con) -> None:
    con.executescript(read_sql("schema.sql"))
    with transaction(con):
        con.executemany("INSERT INTO marketplaces (id, code, name) VALUES (?, ?, ?)",
                        [(1, "ozon", "Ozon"), (2, "wb", "Wildberries")])
        places = dict(con.execute("SELECT code, id FROM marketplaces").fetchall())
        products = {n: ops.get_or_create_product(con, n) for n in ("Товар А", "Товар Б")}
        con.executemany("INSERT INTO listings (marketplace_id, external_sku, title, product_id) VALUES (?, ?, ?, ?)",
                        [(places[code], sku, name, products[name]) for code, sku, name in LISTINGS])
        for date, product, qty, cost in RECEIPTS:
            ops.add_receipt(con, products[product], date, qty, cost)
        for date, code, product, qty, price, (commission, logistics, ads), external_id in SALES:
            ops.add_sale(con, products[product], places[code], date, qty, price,
                         {"commission": commission, "logistics": logistics, "ads": ads}, external_id)
        con.execute("DELETE FROM changes")  # журнал начинается с действий пользователя
    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def ensure(reset: bool = False) -> None:
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and not reset:
        con = connect(path)
        version = con.execute("PRAGMA user_version").fetchone()[0]
        con.close()
        if version != SCHEMA_VERSION:
            raise OutdatedDatabase(f"База {path} создана другой версией программы или повреждена.")
        return
    # Собираем базу рядом и подменяем файл целиком: прерванный запуск не оставит пустую базу.
    draft = path.with_suffix(".new")
    draft.unlink(missing_ok=True)
    con = connect(draft)
    try:
        create(con)
    finally:
        con.close()
    os.replace(draft, path)
