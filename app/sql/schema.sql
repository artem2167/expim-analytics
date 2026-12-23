-- Схема прототипа (SQLite). Деньги — целые копейки, даты — ISO 'YYYY-MM-DD' по Москве.
-- Целевая схема полной системы: docs/target_schema.sql

-- ===== Справочники =====
CREATE TABLE products (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE marketplaces (
    id   INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL
);

-- Один товар — разные идентификаторы на площадках. product_id NULL = ещё не сопоставлен.
CREATE TABLE listings (
    id             INTEGER PRIMARY KEY,
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    external_sku   TEXT    NOT NULL,
    title          TEXT    NOT NULL,
    product_id     INTEGER REFERENCES products(id),
    UNIQUE (marketplace_id, external_sku)
);

-- ===== Операции =====
-- Каждое поступление — отдельная партия FIFO со своей ценой.
CREATE TABLE receipts (
    id           INTEGER PRIMARY KEY,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    receipt_date TEXT    NOT NULL,
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost    INTEGER NOT NULL CHECK (unit_cost > 0)
);

CREATE TABLE sales (
    id             INTEGER PRIMARY KEY,
    product_id     INTEGER NOT NULL REFERENCES products(id),
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    external_id    TEXT,                       -- «отправление/товар» с площадки; NULL = введена вручную
    sale_date      TEXT    NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity > 0),
    unit_price     INTEGER NOT NULL CHECK (unit_price > 0),
    UNIQUE (marketplace_id, external_id)       -- повторная загрузка не создаст дубль
);

-- Расходы строками, а не колонками: новый вид расхода не меняет таблицу sales.
CREATE TABLE sale_expenses (
    sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    type    TEXT    NOT NULL CHECK (type IN ('commission', 'logistics', 'ads')),
    amount  INTEGER NOT NULL CHECK (amount >= 0),
    PRIMARY KEY (sale_id, type)
);

-- Возврат учитывается своей датой и не переписывает день продажи.
CREATE TABLE returns (
    id                INTEGER PRIMARY KEY,
    sale_id           INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    external_id       TEXT,
    return_date       TEXT    NOT NULL,
    quantity          INTEGER NOT NULL CHECK (quantity > 0),
    refund            INTEGER NOT NULL CHECK (refund >= 0),            -- возвращено покупателю
    commission_refund INTEGER NOT NULL DEFAULT 0 CHECK (commission_refund >= 0),
    logistics         INTEGER NOT NULL DEFAULT 0 CHECK (logistics >= 0),
    resellable        INTEGER NOT NULL CHECK (resellable IN (0, 1)),   -- 0 = брак, стоимость в потерях
    UNIQUE (sale_id, external_id)
);

-- ===== FIFO: производные данные, полностью пересобираются из операций =====
-- Из какой партии сколько штук ушло в продажу. Если сумма меньше количества в продаже,
-- остальное — «без себестоимости»: площадка продала товар, которого нет в учёте.
CREATE TABLE fifo_allocations (
    sale_id    INTEGER NOT NULL REFERENCES sales(id)    ON DELETE CASCADE,
    receipt_id INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (sale_id, receipt_id)
);

-- В какую партию вернулись годные штуки: так сохраняется их исходная цена закупки.
CREATE TABLE return_allocations (
    return_id  INTEGER NOT NULL REFERENCES returns(id)  ON DELETE CASCADE,
    receipt_id INTEGER NOT NULL REFERENCES receipts(id) ON DELETE CASCADE,
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (return_id, receipt_id)
);

-- ===== Загрузка с площадок =====
CREATE TABLE sync_runs (
    id             INTEGER PRIMARY KEY,
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    started_at     TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    received       INTEGER NOT NULL,
    created        INTEGER NOT NULL,
    updated        INTEGER NOT NULL,
    unchanged      INTEGER NOT NULL,
    waiting        INTEGER NOT NULL,           -- ждут сопоставления товара или своей продажи
    control_total  INTEGER NOT NULL,           -- сумма продаж по данным площадки
    loaded_total   INTEGER NOT NULL            -- та же сумма по разобранным строкам
);

-- Ответ площадки как есть. Изменившаяся запись добавляется новой версией.
CREATE TABLE raw_records (
    id             INTEGER PRIMARY KEY,
    sync_run_id    INTEGER NOT NULL REFERENCES sync_runs(id),
    marketplace_id INTEGER NOT NULL REFERENCES marketplaces(id),
    external_id    TEXT    NOT NULL,
    external_sku   TEXT    NOT NULL,
    payload        TEXT    NOT NULL,
    is_current     INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX ux_raw_current ON raw_records (marketplace_id, external_id) WHERE is_current;

-- ===== Журнал: что изменилось и почему =====
-- Суммы «до» и «после» — по товарам, которых коснулось изменение.
CREATE TABLE changes (
    id            INTEGER PRIMARY KEY,
    created_at    TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    title         TEXT    NOT NULL,
    profit_before INTEGER NOT NULL,
    profit_after  INTEGER NOT NULL,
    stock_before  INTEGER NOT NULL,
    stock_after   INTEGER NOT NULL,
    items         TEXT    NOT NULL             -- JSON: операции «было — стало»
);

CREATE INDEX ix_receipts_product_date ON receipts (product_id, receipt_date);
CREATE INDEX ix_sales_product_date    ON sales (product_id, sale_date);
CREATE INDEX ix_sales_date            ON sales (sale_date);
CREATE INDEX ix_returns_date          ON returns (return_date);
CREATE INDEX ix_alloc_receipt         ON fifo_allocations (receipt_id);
CREATE INDEX ix_return_alloc_receipt  ON return_allocations (receipt_id);

-- Экономика одной операции — единственный источник для всех отчётов и детализации.
-- Возврат — отдельная строка со знаком минус на дату возврата.
-- Партии и расходы суммируются подзапросами, а не общим JOIN: иначе продажа из двух партий
-- с тремя расходами размножится в шесть строк и задвоит суммы.
CREATE VIEW v_operation_economics AS
SELECT 'sale' AS kind, s.id, s.id AS sale_id, s.sale_date AS op_date, s.quantity, s.unit_price,
       s.product_id,     p.name AS product,
       s.marketplace_id, m.name AS marketplace,
       s.quantity * s.unit_price AS revenue,
       COALESCE((SELECT SUM(a.quantity * r.unit_cost)
                 FROM fifo_allocations a JOIN receipts r ON r.id = a.receipt_id
                 WHERE a.sale_id = s.id), 0) AS cogs,
       COALESCE((SELECT amount FROM sale_expenses WHERE sale_id = s.id AND type = 'commission'), 0) AS commission,
       COALESCE((SELECT amount FROM sale_expenses WHERE sale_id = s.id AND type = 'logistics'), 0)  AS logistics,
       COALESCE((SELECT amount FROM sale_expenses WHERE sale_id = s.id AND type = 'ads'), 0)        AS ads,
       s.quantity - COALESCE((SELECT SUM(quantity) FROM fifo_allocations WHERE sale_id = s.id), 0)  AS uncovered,
       1 AS resellable
FROM sales s
JOIN products p     ON p.id = s.product_id
JOIN marketplaces m ON m.id = s.marketplace_id
UNION ALL
SELECT 'return', t.id, t.sale_id, t.return_date, -t.quantity, s.unit_price,
       s.product_id, p.name, s.marketplace_id, m.name,
       -t.refund,
       -COALESCE((SELECT SUM(a.quantity * r.unit_cost)
                  FROM return_allocations a JOIN receipts r ON r.id = a.receipt_id
                  WHERE a.return_id = t.id), 0),
       -t.commission_refund,
       t.logistics,
       0,
       0,
       t.resellable
FROM returns t
JOIN sales s        ON s.id = t.sale_id
JOIN products p     ON p.id = s.product_id
JOIN marketplaces m ON m.id = s.marketplace_id;
