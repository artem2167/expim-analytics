-- Прибыль по связке «товар × площадка» за период. Границы включительно, NULL = без границы.
-- Период отбирает операции, но не влияет на FIFO: партии распределены по всей истории.
-- MATERIALIZED: экономика каждой операции считается один раз. Без него SQLite повторяет
-- подзапросы представления при группировке, и отчёт на 200 тыс. продаж в 2–3 раза медленнее.
WITH picked AS MATERIALIZED (
    SELECT *
    FROM v_operation_economics
    WHERE (:date_from IS NULL OR op_date >= :date_from)
      AND (:date_to   IS NULL OR op_date <= :date_to)
)
SELECT product_id, product,
       marketplace_id, marketplace,
       COUNT(*)        AS operations,
       SUM(quantity)   AS quantity,
       SUM(revenue)    AS revenue,
       SUM(cogs)       AS cogs,
       SUM(commission) AS commission,
       SUM(logistics)  AS logistics,
       SUM(ads)        AS ads,
       SUM(revenue - cogs - commission - logistics - ads) AS profit,
       SUM(uncovered)  AS uncovered
FROM picked
GROUP BY product_id, product, marketplace_id, marketplace
ORDER BY profit DESC;
