import random

import pytest

from app.fifo import Lot, Return, Sale, allocate

LOTS = [Lot(1, "2026-12-01", 1), Lot(2, "2026-12-03", 3)]


def test_sale_spans_two_lots_and_next_sale_continues():
    r = allocate(LOTS, [Sale(10, "2026-12-05", 2), Sale(11, "2026-12-06", 1)])
    assert r.sold == {(10, 1): 1, (10, 2): 1, (11, 2): 1}
    assert not r.uncovered


def test_sale_cannot_use_goods_received_later():
    assert allocate(LOTS, [Sale(10, "2026-12-02", 2)]).uncovered == {10: 1}


def test_same_day_receipt_is_available():
    assert not allocate([Lot(1, "2026-12-01", 1)], [Sale(1, "2026-12-01", 1)]).uncovered


def test_good_return_goes_to_the_end_of_the_queue_with_its_own_cost():
    r = allocate(LOTS, [Sale(10, "2026-12-04", 1), Sale(11, "2026-12-06", 4)],
                 [Return(5, "2026-12-05", 1, 10, True)])
    assert r.returned == {(5, 1): 1}
    assert r.sold == {(10, 1): 1, (11, 2): 3, (11, 1): 1}


def test_defective_return_is_not_back_in_stock():
    r = allocate(LOTS, [Sale(10, "2026-12-04", 1), Sale(11, "2026-12-06", 4)],
                 [Return(5, "2026-12-05", 1, 10, False)])
    assert not r.returned
    assert r.uncovered == {11: 1}


@pytest.mark.parametrize("seed", range(40))
def test_matches_unit_by_unit_model(seed):
    """Независимая модель: каждая штука — отдельный предмет, день проигрывается по шагам."""
    rnd = random.Random(seed)
    days = [f"2026-12-{d:02}" for d in range(1, 13)]
    lots = [Lot(i, rnd.choice(days), rnd.randint(1, 5)) for i in range(1, 6)]
    sales = [Sale(i, rnd.choice(days), rnd.randint(1, 4)) for i in range(1, 8)]
    returns = [Return(i, rnd.choice([d for d in days if d >= s.date]), rnd.randint(1, s.quantity), s.id, rnd.random() < .6)
               for i, s in enumerate(rnd.sample(sales, 4), 1)]

    shelf, bought, sold, returned, uncovered = [], {}, {}, {}, {}
    for day in days:
        for lot in lots:
            if lot.date == day:
                shelf += [lot.id] * lot.quantity
        for s in sales:
            if s.date == day:
                bought[s.id], shelf = shelf[:s.quantity], shelf[s.quantity:]
                for unit in bought[s.id]:
                    sold[s.id, unit] = sold.get((s.id, unit), 0) + 1
                if len(bought[s.id]) < s.quantity:
                    uncovered[s.id] = s.quantity - len(bought[s.id])
        for t in returns:
            if t.date == day and t.resellable:
                for unit in bought[t.sale_id][:t.quantity]:
                    shelf.append(unit)
                    returned[t.id, unit] = returned.get((t.id, unit), 0) + 1

    r = allocate(lots[::-1], sales[::-1], returns[::-1])  # порядок на входе не важен
    assert (r.sold, r.returned, r.uncovered) == (sold, returned, uncovered)
