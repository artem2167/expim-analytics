"""Чистый расчёт FIFO одного товара: без базы и веба, поэтому легко проверяется тестами."""
from collections import Counter, deque
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Lot:
    id: int
    date: str  # ISO, сравнивается как строка
    quantity: int


@dataclass(frozen=True)
class Sale:
    id: int
    date: str
    quantity: int


@dataclass(frozen=True)
class Return:
    id: int
    date: str
    quantity: int
    sale_id: int
    resellable: bool  # брак в запас не возвращается


@dataclass
class Result:
    sold: Counter       # (id продажи, id партии) -> штук
    returned: Counter   # (id возврата, id партии) -> штук, только годные
    uncovered: Counter  # id продажи -> штук, для которых не нашлось партии


def allocate(lots: Iterable[Lot], sales: Iterable[Sale], returns: Iterable[Return] = ()) -> Result:
    """Проигрывает операции по датам. Склад — очередь: списываем с начала, кладём в конец.

    Порядок внутри дня: поступления, продажи, возвраты; затем по id.
    Возвращённая штука встаёт в конец очереди, но помнит партию и её цену.
    """
    events = sorted(
        [(x.date, 0, x.id, x) for x in lots]
        + [(x.date, 1, x.id, x) for x in sales]
        + [(x.date, 2, x.id, x) for x in returns],
        key=lambda e: e[:3])
    stock: deque[list[int]] = deque()       # [id партии, штук]
    at_buyer: dict[int, list[list[int]]] = {}  # продажа -> [[id партии, штук ещё не возвращено]]
    result = Result(Counter(), Counter(), Counter())

    for _, _, _, op in events:
        if isinstance(op, Lot):
            stock.append([op.id, op.quantity])

        elif isinstance(op, Sale):
            need = op.quantity
            taken = at_buyer[op.id] = []
            while need and stock:
                lot_id, available = stock[0]
                take = min(need, available)
                taken.append([lot_id, take])
                result.sold[op.id, lot_id] += take
                need -= take
                stock[0][1] -= take
                if not stock[0][1]:
                    stock.popleft()
            if need:
                result.uncovered[op.id] = need

        else:
            left = op.quantity
            for part in at_buyer.get(op.sale_id, []):
                take = min(left, part[1])
                if take:
                    part[1] -= take
                    left -= take
                    if op.resellable:
                        result.returned[op.id, part[0]] += take
                        stock.append([part[0], take])
    return result
