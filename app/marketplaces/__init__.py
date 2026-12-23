"""Адаптеры площадок. Каждый модуль даёт три функции:

    records(response) -> list[dict]   разбить ответ на отдельные записи, как прислала площадка
    parse(payload)    -> Record       перевести запись в общий вид
    control_total(response) -> int    сумма продаж по данным самой площадки, копейки

Ядро знает только Record, поэтому смена API площадки меняет один файл.
"""
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass(frozen=True)
class Record:
    kind: str                 # sale | return
    external_id: str
    sku: str
    title: str
    date: str                 # учётная дата по Москве
    quantity: int
    unit_price: int = 0
    expenses: dict = field(default_factory=dict)
    cancelled: bool = False
    # только для возврата
    sale_external_id: str = ""
    refund: int = 0
    commission_refund: int = 0
    logistics: int = 0
    resellable: bool = True


def kopecks(value) -> int:
    return int((Decimal(str(value)) * 100).to_integral_value())
