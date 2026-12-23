import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, BaseModel, Field, model_validator

from . import operations as ops
from . import demo, reports, seed, sync
from .db import connect, transaction

STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    seed.ensure()
    if demo.enabled():
        demo.start()
    yield


app = FastAPI(title="EXPIM: управленческая аналитика", lifespan=lifespan)


def get_db(request: Request):
    if demo.enabled():
        visitor = request.cookies.get(demo.COOKIE)
        if not demo.is_visitor(visitor):
            raise HTTPException(403, "Откройте главную страницу: демо создаёт копию данных для браузера с включёнными cookie.")
        con = demo.open_copy(visitor)
    else:
        con = connect()
    try:
        yield con
    finally:
        con.close()


# --- Ввод: рубли с копейками приходят как Decimal, дальше везде целые копейки ---

FIRST_DAY = date(2020, 1, 1)


def real_day(value: date) -> date:
    """Опечатка в годе незаметно сломала бы порядок партий, поэтому отсекаем её на входе."""
    if not FIRST_DAY <= value <= date.today():
        raise ValueError("дата вне допустимых границ")
    return value


OperationDate = Annotated[date, AfterValidator(real_day)]
Id = Annotated[int, Field(ge=1, le=2**63 - 1)]  # больше SQLite не хранит
Quantity = Annotated[int, Field(gt=0, le=1_000_000)]
Price = Annotated[Decimal, Field(gt=0, le=100_000_000, decimal_places=2)]
Expense = Annotated[Decimal, Field(ge=0, le=100_000_000, decimal_places=2)]


def kopecks(rubles: Decimal) -> int:
    return int(rubles * 100)


class ReceiptIn(BaseModel):
    date: OperationDate
    product_id: Id | None = None
    product_name: str | None = Field(None, max_length=120)
    quantity: Quantity
    unit_cost: Price

    @model_validator(mode="after")
    def one_product(self):
        self.product_name = (self.product_name or "").strip() or None
        if (self.product_id is None) == (self.product_name is None):
            raise ValueError("Укажите товар из списка или название нового")
        return self


class SaleIn(BaseModel):
    date: OperationDate
    product_id: Id
    marketplace_id: Id
    quantity: Quantity
    unit_price: Price
    commission: Expense = Decimal(0)
    logistics: Expense = Decimal(0)
    ads: Expense = Decimal(0)


class ReturnIn(BaseModel):
    sale_id: Id
    date: OperationDate
    quantity: Quantity
    resellable: bool
    commission_refund: Expense = Decimal(0)
    logistics: Expense = Decimal(0)


class SyncIn(BaseModel):
    marketplace: Literal["ozon", "wb"]
    snapshot: Literal["first", "corrected"]


class MatchIn(BaseModel):
    product_id: Id | None = None
    product_name: str | None = Field(None, max_length=120)


class Period(BaseModel):
    date_from: date | None = None
    date_to: date | None = None

    def iso(self) -> dict:
        return {k: v.isoformat() if v else None for k, v in self}


Db = Annotated[object, Depends(get_db)]
PeriodQ = Annotated[Period, Query()]

FIELD_NAMES = {
    "date": "Дата", "product_id": "Товар", "product_name": "Название товара",
    "marketplace_id": "Площадка", "quantity": "Количество", "unit_cost": "Цена закупки",
    "unit_price": "Цена за единицу", "commission": "Комиссия", "logistics": "Логистика",
    "ads": "Реклама", "commission_refund": "Возвращённая комиссия", "date_from": "Начало периода", "date_to": "Конец периода",
}


@app.exception_handler(RequestValidationError)
async def invalid_input(_: Request, exc: RequestValidationError):
    fields = [FIELD_NAMES[e["loc"][-1]] for e in exc.errors() if e["loc"][-1] in FIELD_NAMES]
    detail = ("Проверьте поля: " + ", ".join(dict.fromkeys(fields))) if fields \
        else "Проверьте заполнение формы"
    if FIELD_NAMES["date"] in fields:
        detail += f". Дата должна быть от {FIRST_DAY:%d.%m.%Y} до сегодняшней"
    return JSONResponse({"detail": detail}, status_code=422)


@app.exception_handler(ops.OperationError)
async def rejected(_: Request, exc: ops.OperationError):
    return JSONResponse({"detail": str(exc)},
                        status_code=404 if isinstance(exc, ops.NotFoundError) else 409)


@app.exception_handler(sqlite3.OperationalError)
async def database_error(_: Request, exc: sqlite3.OperationalError):
    if demo.enabled() and exc.sqlite_errorcode == sqlite3.SQLITE_FULL:
        return JSONResponse({"detail": "Копия демо заполнена. Верните исходные данные."}, status_code=409)
    raise exc


@app.get("/api/directories")
def get_directories(db: Db):
    return reports.directories(db)


@app.get("/api/summary")
def get_summary(db: Db, period: PeriodQ):
    return reports.summary(db, **period.iso())


@app.get("/api/operations")
def get_operations(db: Db, date_from: date | None = None, date_to: date | None = None,
                   product_id: Id | None = None, marketplace_id: Id | None = None):
    period = Period(date_from=date_from, date_to=date_to)
    return reports.operations(db, **period.iso(), product_id=product_id, marketplace_id=marketplace_id)


@app.get("/api/receipts")
def get_receipts(db: Db, period: PeriodQ):
    return reports.receipts(db, **period.iso())


@app.get("/api/changes")
def get_changes(db: Db):
    return reports.changes(db)


@app.get("/api/sync")
def get_sync(db: Db):
    return reports.sync_status(db)


@app.post("/api/receipts", status_code=201)
def post_receipt(db: Db, body: ReceiptIn):
    with transaction(db):
        product_id = body.product_id or ops.get_or_create_product(db, body.product_name)
        new_id = ops.add_receipt(db, product_id, body.date.isoformat(),
                                 body.quantity, kopecks(body.unit_cost))
    return {"id": new_id}


@app.post("/api/sales", status_code=201)
def post_sale(db: Db, body: SaleIn):
    with transaction(db):
        new_id = ops.add_sale(
            db, body.product_id, body.marketplace_id, body.date.isoformat(),
            body.quantity, kopecks(body.unit_price),
            {k: kopecks(getattr(body, k)) for k in reports.EXPENSES})
    return {"id": new_id}


@app.post("/api/returns", status_code=201)
def post_return(db: Db, body: ReturnIn):
    with transaction(db):
        new_id = ops.add_return(db, body.sale_id, body.date.isoformat(), body.quantity, body.resellable,
                                kopecks(body.commission_refund), kopecks(body.logistics))
    return {"id": new_id}


@app.post("/api/sync")
def post_sync(db: Db, body: SyncIn):
    with transaction(db):
        return sync.run(db, body.marketplace, body.snapshot)


@app.post("/api/listings/{listing_id}/match")
def post_match(db: Db, listing_id: Id, body: MatchIn):
    name = (body.product_name or "").strip()
    if (body.product_id is None) == (not name):
        raise ops.OperationError("Выберите товар из списка или укажите название нового.")
    with transaction(db):
        return sync.match_listing(db, listing_id, body.product_id or ops.get_or_create_product(db, name))


@app.delete("/api/{table}/{row_id}", status_code=204)
def delete_operation(db: Db, table: Literal["receipts", "sales", "returns"], row_id: Id):
    with transaction(db):
        ops.delete_operation(db, table, row_id)


@app.post("/api/demo/reset", status_code=204)
def post_demo_reset(db: Db):
    if not demo.enabled():
        raise HTTPException(404, "Доступно только в демо-режиме.")
    demo.reset(db)


@app.get("/")
def index(request: Request):
    if not demo.enabled():
        return FileResponse(STATIC / "index.html")
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    response = HTMLResponse(page.replace("<body>", '<body class="demo">', 1),
                            headers={"X-Robots-Tag": "noindex", "Cache-Control": "no-store"})
    if not demo.is_visitor(request.cookies.get(demo.COOKIE)):
        response.set_cookie(demo.COOKIE, demo.new_visitor(), httponly=True, samesite="lax")
    return response


app.mount("/static", StaticFiles(directory=STATIC), name="static")
