from app import reports, sync
from app.db import transaction

RUB = 100


def load(con, code, snapshot):
    with transaction(con):
        return sync.run(con, code, snapshot)


def counts(result):
    return tuple(result[k] for k in ("created", "updated", "unchanged", "waiting"))


def test_repeated_load_changes_nothing(con):
    # Две продажи и так были в учёте, один артикул не сопоставлен.
    first = load(con, "ozon", "first")
    assert counts(first) == (3, 0, 2, 1)
    assert first["control_total"] == first["loaded_total"]
    before = reports.summary(con)
    assert counts(load(con, "ozon", "first")) == (0, 0, 5, 1)
    assert reports.summary(con) == before
    assert len(reports.changes(con)) == 1
    assert con.execute("SELECT COUNT(*) FROM raw_records").fetchone()[0] == 6


def test_two_products_in_one_posting_and_moscow_date(con):
    load(con, "ozon", "first")
    # Отправление OZ-1010 доставлено 08.12 в 22:30 UTC, то есть 09.12 по Москве.
    rows = reports.operations(con, "2026-12-09", "2026-12-09")["operations"]
    assert [r["product"] for r in rows] == ["Товар А", "Товар Б"]


def test_backdated_correction_updates_operation_and_keeps_history(con):
    load(con, "ozon", "first")
    before = reports.summary(con)["total"]["profit"]
    assert counts(load(con, "ozon", "corrected")) == (0, 1, 4, 1)
    assert reports.summary(con)["total"]["profit"] == before - 60 * RUB
    item, = reports.changes(con)[0]["items"]
    assert item["reason"] == "edited"
    assert item["fields"] == [{"field": "commission", "before": 300 * RUB, "after": 360 * RUB}]
    versions = con.execute("SELECT is_current FROM raw_records WHERE external_id = 'OZ-1001/501' ORDER BY id").fetchall()
    assert [v[0] for v in versions] == [0, 1]


def test_marketplace_sale_without_stock_is_kept_and_flagged(con):
    load(con, "wb", "first")
    row = reports.operations(con, "2026-12-12", "2026-12-12")["operations"][0]
    assert (row["quantity"], row["uncovered"], row["cogs"]) == (2, 1, 1000 * RUB)
    assert reports.summary(con)["total"]["uncovered"] == 1


def test_cancelled_sale_and_defective_return(con):
    load(con, "wb", "first")
    assert counts(load(con, "wb", "corrected")) == (1, 2, 1, 0)
    assert counts(load(con, "wb", "corrected")) == (0, 0, 4, 0)
    assert not reports.operations(con, "2026-12-10", "2026-12-10")["operations"]
    assert reports.operations(con, "2026-12-13", "2026-12-13")["total"]["profit"] == (-1500 + 150 - 40) * RUB


def test_return_waits_for_its_sale(con):
    con.execute("DELETE FROM sales WHERE external_id = 'OZ-1003/502'")
    response = sync.fetch("ozon", "first")
    response["result"]["postings"] = []
    records = [sync.ozon.parse(p) for p in sync.ozon.records(response)]
    with transaction(con):
        assert sync._write(con, 1, records, "Загрузка")["waiting"] == 1


def test_matching_listing_posts_waiting_sales(con):
    load(con, "ozon", "first")
    listing, = reports.sync_status(con)["unmatched"]
    assert listing["external_sku"] == "777"
    with transaction(con):
        sync.match_listing(con, listing["id"], 2)
    assert reports.operations(con, "2026-12-11", "2026-12-11")["total"]["revenue"] == 900 * RUB
    assert reports.sync_status(con)["unmatched"] == []
