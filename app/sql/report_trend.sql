-- Прибыль и выручка по дням (:length = 10) или месяцам (:length = 7).
WITH picked AS MATERIALIZED (
    SELECT substr(op_date, 1, :length) AS bucket,
           revenue, cogs, commission, logistics, ads
    FROM v_operation_economics
    WHERE (:date_from IS NULL OR op_date >= :date_from)
      AND (:date_to   IS NULL OR op_date <= :date_to)
)
SELECT bucket,
       SUM(revenue) AS revenue,
       SUM(revenue - cogs - commission - logistics - ads) AS profit
FROM picked
GROUP BY bucket
ORDER BY bucket;
