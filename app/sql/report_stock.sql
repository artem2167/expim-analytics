-- Партии и их остаток на конец дня :date_to (NULL = после всех операций).
-- Остаток = поступило − продано + вернулось годным.
SELECT r.id, r.product_id, p.name AS product, r.receipt_date, r.quantity, r.unit_cost,
       r.quantity
       - COALESCE((SELECT SUM(a.quantity)
                   FROM fifo_allocations a JOIN sales s ON s.id = a.sale_id
                   WHERE a.receipt_id = r.id
                     AND (:date_to IS NULL OR s.sale_date <= :date_to)), 0)
       + COALESCE((SELECT SUM(a.quantity)
                   FROM return_allocations a JOIN returns t ON t.id = a.return_id
                   WHERE a.receipt_id = r.id
                     AND (:date_to IS NULL OR t.return_date <= :date_to)), 0) AS remaining
FROM receipts r
JOIN products p ON p.id = r.product_id
WHERE (:date_to IS NULL OR r.receipt_date <= :date_to)
ORDER BY p.name, r.receipt_date, r.id;
