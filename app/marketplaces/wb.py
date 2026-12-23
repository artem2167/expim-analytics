"""Wildberries. Формат ответа — упрощённая имитация для прототипа, не копия реального API.
Особенности: плоские строки, продажи и возвраты вперемешку, дата уже московская."""
from . import Record, kopecks


def records(response: dict) -> list[dict]:
    # Продажи раньше возвратов: возврату нужна его продажа.
    return sorted(response["rows"], key=lambda r: r["docTypeName"] == "Возврат")


def control_total(response: dict) -> int:
    return kopecks(response["salesTotal"])


def parse(r: dict) -> Record:
    common = {"sku": str(r["nmId"]), "title": r["subject"], "date": r["saleDt"][:10], "quantity": r["quantity"]}
    if r["docTypeName"] == "Возврат":
        return Record(kind="return", external_id=r["srid"], sale_external_id=r["saleSrid"],
                      refund=kopecks(r["retailPrice"] * r["quantity"]),
                      commission_refund=kopecks(r["commissionRub"]), logistics=kopecks(r["deliveryRub"]),
                      resellable=not r["isDefect"], **common)
    return Record(kind="sale", external_id=r["srid"], unit_price=kopecks(r["retailPrice"]),
                  expenses={"commission": kopecks(r["commissionRub"]), "logistics": kopecks(r["deliveryRub"]),
                            "ads": kopecks(r["promoRub"])},
                  cancelled=r["isCancel"], **common)
