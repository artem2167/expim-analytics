"""Ozon. Формат ответа — упрощённая имитация для прототипа, не копия реального API.
Особенности: в одном отправлении несколько товаров, время приходит в UTC."""
from datetime import datetime, timedelta, timezone

from . import Record, kopecks

MOSCOW = timezone(timedelta(hours=3))


def _moscow_date(utc: str) -> str:
    return datetime.fromisoformat(utc.replace("Z", "+00:00")).astimezone(MOSCOW).date().isoformat()


def records(response: dict) -> list[dict]:
    result = response["result"]
    sales = [{**{k: v for k, v in p.items() if k != "products"}, "product": item}
             for p in result["postings"] for item in p["products"]]
    return sales + result["returns"]


def control_total(response: dict) -> int:
    return kopecks(response["result"]["sales_total"])


def parse(p: dict) -> Record:
    if "return_id" in p:
        return Record(
            kind="return", external_id=f"return/{p['return_id']}", sku=str(p["sku"]), title=p["name"],
            date=_moscow_date(p["returned_at"]), quantity=p["quantity"],
            sale_external_id=f"{p['posting_number']}/{p['sku']}", refund=kopecks(p["refund"]),
            commission_refund=kopecks(p["commission_refund"]), logistics=kopecks(p["logistics"]),
            resellable=p["condition"] == "good")
    item = p["product"]
    return Record(
        kind="sale", external_id=f"{p['posting_number']}/{item['sku']}", sku=str(item["sku"]),
        title=item["name"], date=_moscow_date(p["delivered_at"]), quantity=item["quantity"],
        unit_price=kopecks(item["price"]),
        expenses={k: kopecks(item[k]) for k in ("commission", "logistics", "ads")},
        cancelled=p["status"] == "cancelled")
