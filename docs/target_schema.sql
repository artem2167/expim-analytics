-- Целевая схема полной системы, PostgreSQL 15+.
-- Прототип использует её упрощённое подмножество: app/sql/schema.sql.
-- Деньги — BIGINT в копейках. Время — TIMESTAMPTZ, учётная дата операции — DATE по Москве.

-- ===== 1. Справочники =====

CREATE TABLE products (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku        TEXT NOT NULL UNIQUE,            -- внутренний артикул компании
    name       TEXT NOT NULL,
    is_active  BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE marketplaces (
    id    SMALLINT PRIMARY KEY,
    code  TEXT NOT NULL UNIQUE,                 -- ozon, wb
    name  TEXT NOT NULL
);

-- Кабинетов у одной площадки может быть несколько (разные юрлица).
CREATE TABLE marketplace_accounts (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    marketplace_id  SMALLINT NOT NULL REFERENCES marketplaces(id),
    name            TEXT NOT NULL,
    secret_ref      TEXT NOT NULL,              -- имя ключа в хранилище секретов, не сам ключ
    UNIQUE (marketplace_id, name)
);

-- Один товар — разные идентификаторы на площадках.
CREATE TABLE marketplace_listings (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id   BIGINT NOT NULL REFERENCES marketplace_accounts(id),
    external_id  TEXT   NOT NULL,               -- Ozon sku / WB nmId
    offer_id     TEXT,                          -- артикул продавца на площадке
    product_id   BIGINT REFERENCES products(id),-- NULL = ещё не сопоставлен, виден в контроле качества
    UNIQUE (account_id, external_id)
);

-- ===== 2. Загрузка из API =====

CREATE TABLE sync_runs (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id     BIGINT NOT NULL REFERENCES marketplace_accounts(id),
    dataset        TEXT   NOT NULL,             -- sales, finance, listings
    period_from    DATE   NOT NULL,
    period_to      DATE   NOT NULL,
    status         TEXT   NOT NULL CHECK (status IN ('running', 'success', 'failed')),
    rows_received  INTEGER NOT NULL DEFAULT 0,
    control_total  BIGINT,                      -- итог по данным площадки, если она его отдаёт
    loaded_total   BIGINT,                      -- тот же итог по нашим строкам
    error          TEXT,
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at    TIMESTAMPTZ,
    CHECK (period_from <= period_to)
);

-- Ответ площадки как есть. Каждая изменившаяся версия — новая строка.
CREATE TABLE raw_records (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sync_run_id   BIGINT NOT NULL REFERENCES sync_runs(id),
    account_id    BIGINT NOT NULL REFERENCES marketplace_accounts(id),
    dataset       TEXT   NOT NULL,
    external_id   TEXT   NOT NULL,
    payload       JSONB  NOT NULL,
    payload_hash  TEXT   NOT NULL,
    is_current    BOOLEAN NOT NULL DEFAULT TRUE,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Не больше одной действующей версии. История сохраняет даже возврат к прежнему значению.
CREATE UNIQUE INDEX ux_raw_current ON raw_records (account_id, dataset, external_id) WHERE is_current;

-- ===== 3. Товарные операции =====

CREATE TABLE receipts (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id    BIGINT  NOT NULL REFERENCES products(id),
    receipt_date  DATE    NOT NULL,
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost     BIGINT  NOT NULL CHECK (unit_cost >= 0),
    document_no   TEXT
);

CREATE TABLE sales (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id     BIGINT  NOT NULL REFERENCES marketplace_accounts(id),
    external_id    TEXT    NOT NULL,            -- номер операции или отправления на площадке
    listing_id     BIGINT  NOT NULL REFERENCES marketplace_listings(id),
    sale_date      DATE    NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price     BIGINT  NOT NULL CHECK (unit_price >= 0),
    is_cancelled   BOOLEAN NOT NULL DEFAULT FALSE,
    raw_record_id  BIGINT  REFERENCES raw_records(id),
    -- В одном отправлении бывает несколько товаров, поэтому артикул входит в ключ.
    UNIQUE (account_id, external_id, listing_id)
);

-- Возврат уменьшает выручку датой возврата, прошлый период не переписывает.
CREATE TABLE sale_returns (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id     BIGINT  NOT NULL REFERENCES marketplace_accounts(id),
    external_id    TEXT    NOT NULL,
    sale_id        BIGINT  NOT NULL REFERENCES sales(id),
    return_date    DATE    NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    refund_amount  BIGINT  NOT NULL CHECK (refund_amount >= 0),
    is_resellable  BOOLEAN NOT NULL,            -- FALSE = брак: в остаток не возвращается, стоимость идёт в потери
    raw_record_id  BIGINT  REFERENCES raw_records(id),
    UNIQUE (account_id, external_id, sale_id)
);

-- ===== 4. FIFO (производные данные, пересобираются) =====

-- Из какой партии сколько штук ушло в продажу. Если сумма меньше количества в продаже, остальное —
-- «без себестоимости»: площадка продала товар, поступления которого нет в учёте. Такая продажа
-- принимается и помечается в отчёте, а не отбрасывается.
CREATE TABLE fifo_allocations (
    sale_id     BIGINT  NOT NULL REFERENCES sales(id)    ON DELETE CASCADE,
    receipt_id  BIGINT  NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (sale_id, receipt_id)
);

-- В какую партию вернулся годный товар: сохраняется его исходная цена закупки.
CREATE TABLE return_allocations (
    return_id   BIGINT  NOT NULL REFERENCES sale_returns(id) ON DELETE CASCADE,
    receipt_id  BIGINT  NOT NULL REFERENCES receipts(id)     ON DELETE CASCADE,
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (return_id, receipt_id)
);

-- Что пересчитать: изменения задним числом ставят товар в очередь с самой ранней даты.
CREATE TABLE fifo_recalc_queue (
    product_id  BIGINT PRIMARY KEY REFERENCES products(id),
    from_date   DATE NOT NULL,
    queued_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ===== 5. Финансы =====

CREATE TABLE expense_types (
    id    SMALLINT PRIMARY KEY,
    code  TEXT NOT NULL UNIQUE,                 -- commission, logistics, ads, storage, penalty, tax, payroll...
    name  TEXT NOT NULL
);

-- Единый журнал денег. sale_id заполнен для прямых расходов; NULL — расход площадки
-- или компании целиком (хранение, зарплата), в отчёте отдельной строкой до распределения.
CREATE TABLE financial_operations (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id       BIGINT   REFERENCES marketplace_accounts(id),
    external_id      TEXT,
    operation_date   DATE     NOT NULL,
    expense_type_id  SMALLINT NOT NULL REFERENCES expense_types(id),
    amount           BIGINT   NOT NULL,         -- плюс = расход, минус = компенсация или сторно
    sale_id          BIGINT   REFERENCES sales(id),
    product_id       BIGINT   REFERENCES products(id),
    raw_record_id    BIGINT   REFERENCES raw_records(id),
    -- Одна строка отчёта площадки содержит и комиссию, и логистику: вид расхода входит в ключ.
    -- NULLS NOT DISTINCT: расход без товара тоже не должен задвоиться при повторной загрузке.
    UNIQUE NULLS NOT DISTINCT (account_id, external_id, expense_type_id, product_id),
    CHECK ((account_id IS NULL) = (external_id IS NULL))
);

-- ===== 6. История, закрытие периода и связь модулей =====

-- Что изменилось и почему: операции «было — стало» после каждой правки или загрузки.
CREATE TABLE changes (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    author         TEXT        NOT NULL,        -- сотрудник или загрузка
    title          TEXT        NOT NULL,
    profit_before  BIGINT      NOT NULL,
    profit_after   BIGINT      NOT NULL,
    items          JSONB       NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Показатели, которые уже видел собственник. Поздние изменения показываются как разница.
CREATE TABLE period_snapshots (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    month       DATE NOT NULL CHECK (EXTRACT(DAY FROM month) = 1),
    product_id  BIGINT NOT NULL REFERENCES products(id),
    account_id  BIGINT NOT NULL REFERENCES marketplace_accounts(id),
    revenue     BIGINT NOT NULL,
    cogs        BIGINT NOT NULL,
    expenses    BIGINT NOT NULL,
    closed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (month, product_id, account_id)
);

-- Событие пишется в одной транзакции с изменением, поэтому новый модуль его не пропустит.
CREATE TABLE outbox_events (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_type    TEXT  NOT NULL,               -- sale.changed, receipt.created, fifo.recalculated
    payload       JSONB NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at  TIMESTAMPTZ
);

-- ===== Индексы под отчёты =====
CREATE INDEX ix_receipts_product_date ON receipts (product_id, receipt_date);
CREATE INDEX ix_sales_date            ON sales (sale_date);
CREATE INDEX ix_sales_listing_date    ON sales (listing_id, sale_date);
CREATE INDEX ix_returns_date          ON sale_returns (return_date);
CREATE INDEX ix_returns_sale          ON sale_returns (sale_id);
CREATE INDEX ix_alloc_receipt         ON fifo_allocations (receipt_id);
CREATE INDEX ix_return_alloc_receipt  ON return_allocations (receipt_id);
CREATE INDEX ix_changes_created       ON changes (created_at);
CREATE INDEX ix_finops_date           ON financial_operations (operation_date);
CREATE INDEX ix_finops_sale           ON financial_operations (sale_id);
CREATE INDEX ix_outbox_unpublished    ON outbox_events (id) WHERE published_at IS NULL;
